"""AI 派发路线复核：判断、解释、处置备忘录，以及读取工具结果的有限规划。

模型只读应用层整理过的批次、路线版本、站点状态、队伍载重和未排原因。
现场联系人、领队手机号不进模型；能否放行由领域规则按站点状态和未排原因判定，
工具不接受任意站点编号、文件路径、SQL 或网络地址。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field, ValidationError

from drop_route.ports.model_client import ModelClient, ModelError

MAX_STEPS = 5
MAX_TEXT = 6000
LIMITS = (
    "只核对本次批次的站点时段/载重/优先级、路线版本状态、队伍载重与未排原因；"
    "不读取现场联系人与领队手机号，不核验收货真伪，也不补登未录入的口头站点。"
)
ALLOWED_TOOLS = {
    "route_context": "读取批次、路线版本、站点状态统计和指标；无参数。",
    "pending_stops": "读取尚未排入路线、已改期、部分送达或未送达的站点及原因；无参数。",
    "stop_context": "读取一个站点的公开信息、状态、归属队伍与未排原因；参数只能是本批内的站点编码。",
    "dispatch_basis": "按领域规则汇总排线前置条件、阻断原因和可放行条件；无参数。",
}


class ReviewError(ValueError):
    """用户可读的复核失败；页面保留当前批次并给重试/手工处理入口。"""


class Citation(BaseModel):
    source: str = Field(default="", max_length=120)
    label: str = Field(default="", max_length=160)
    value: str = Field(default="", max_length=240)


class Judgment(BaseModel):
    severity: Literal["none", "low", "medium", "high"]
    categories: list[str] = Field(default_factory=list, max_length=8)
    rationale: str = Field(min_length=1, max_length=2000)
    citations: list[Citation] = Field(default_factory=list, max_length=12)
    uncertainties: list[str] = Field(default_factory=list, max_length=8)


class Explanation(BaseModel):
    summary: str = Field(min_length=1, max_length=2000)
    points: list[str] = Field(default_factory=list, max_length=8)
    citations: list[Citation] = Field(default_factory=list, max_length=12)
    uncertainty: str = Field(default="", max_length=600)


class Memo(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    body: str = Field(min_length=1, max_length=MAX_TEXT)
    citations: list[Citation] = Field(default_factory=list, max_length=12)


class PlanDecision(BaseModel):
    action: str = Field(min_length=1, max_length=40)
    args: dict[str, Any] = Field(default_factory=dict)
    reason: str = Field(default="", max_length=600)


def _text(value: Any, limit: int = 240) -> str:
    return str(value if value is not None else "")[:limit]


def _public_stop(stop: dict[str, Any]) -> dict[str, Any]:
    reason = stop.get("reason") or {}
    return {
        "stop_id": _text(stop.get("id"), 24),
        "code": _text(stop.get("code"), 24),
        "name": _text(stop.get("name"), 80),
        "address": _text(stop.get("address"), 160),
        "window": _text(stop.get("window"), 24),
        "priority": _text(stop.get("priority"), 12),
        "priority_label": _text(stop.get("priority_label"), 12),
        "demand_kg": stop.get("demand_kg"),
        "team_code": _text(stop.get("team_code"), 16),
        "sequence": stop.get("sequence"),
        "planned_arrival": _text(stop.get("planned_arrival"), 12),
        "planned_departure": _text(stop.get("planned_departure"), 12),
        "state": _text(stop.get("state"), 16),
        "state_label": _text(stop.get("state_label"), 16),
        "reason_code": _text(reason.get("reason_code"), 24),
        "reason_text": _text(reason.get("reason_text"), 300),
        "note": _text(stop.get("note"), 300),
    }


def _public_team(team: dict[str, Any]) -> dict[str, Any]:
    return {
        "team_id": _text(team.get("id"), 24),
        "team_code": _text(team.get("team_code") or team.get("code"), 16),
        "team_name": _text(team.get("team_name") or team.get("name"), 60),
        "vehicle": _text(team.get("vehicle"), 80),
        "capacity_kg": team.get("capacity_kg"),
        "load_kg": team.get("load_kg"),
        "remaining_kg": team.get("remaining_kg"),
        "shift_start": _text(team.get("shift_start"), 12),
        "shift_end": _text(team.get("shift_end"), 12),
        "stop_count": team.get("stop_count"),
    }


def build_context(detail: dict[str, Any]) -> dict[str, Any]:
    """只发送复核所需的公开业务字段；联系人、领队手机号不进模型。"""
    batch = detail.get("batch") or {}
    revision = detail.get("revision") or {}
    raw_stops = detail.get("stops") or []
    raw_teams = detail.get("teams") or []
    stops = [_public_stop(row) for row in raw_stops]
    teams = [_public_team(row) for row in raw_teams]
    totals = detail.get("totals") or {}
    counts = {
        "total": len(stops),
        "assigned": int(totals.get("assigned_stops", 0)),
        "unassigned": int(totals.get("unassigned_stops", 0)),
        "delivered": int(totals.get("delivered", 0)),
        "partial": int(totals.get("partial", 0)),
        "rescheduled": int(totals.get("rescheduled", 0)),
        "pending": int(totals.get("pending", 0)),
        "failed": int(totals.get("failed", 0)),
    }
    counts["problems"] = counts["unassigned"] + counts["failed"] + counts["partial"] + counts["rescheduled"]
    metrics = [
        {"label": "站点总数", "value": str(counts["total"])},
        {"label": "已排", "value": str(counts["assigned"])},
        {"label": "未排", "value": str(counts["unassigned"])},
        {"label": "已送达", "value": str(counts["delivered"])},
        {"label": "部分送达", "value": str(counts["partial"])},
        {"label": "已改期", "value": str(counts["rescheduled"])},
        {"label": "待执行", "value": str(counts["pending"])},
        {"label": "未送达", "value": str(counts["failed"])},
    ]
    return {
        "batch_id": _text(batch.get("id"), 24),
        "batch": {
            "code": _text(batch.get("code"), 32),
            "name": _text(batch.get("name"), 120),
            "dispatch_date": _text(batch.get("dispatch_date"), 12),
            "depot_name": _text(batch.get("depot_name"), 80),
            "status": _text(batch.get("status"), 20),
        },
        "revision": {
            "id": _text(revision.get("id"), 24),
            "revision_no": revision.get("revision_no"),
            "status": _text(revision.get("status"), 16),
            "strategy": _text(revision.get("strategy"), 16),
            "notes": _text(revision.get("notes"), 300),
        },
        "stops": stops,
        "teams": teams,
        "metrics": metrics,
        "counts": counts,
        "allowed_tools": ALLOWED_TOOLS,
        "limits": LIMITS,
    }


def _tool_route_context(context: dict[str, Any]) -> dict[str, Any]:
    batch = context["batch"]
    revision = context["revision"]
    counts = context["counts"]
    return {
        "batch": batch,
        "revision": revision,
        "counts": counts,
        "metrics": context["metrics"],
        "quick_summary": (
            f"批次 {batch['code']}（{batch['dispatch_date']} · {batch['depot_name']}）"
            f"路线版本 {revision['id']} {revision['status']}；{counts['total']} 站，"
            f"{counts['assigned']} 已排、{counts['unassigned']} 未排，"
            f"已送达 {counts['delivered']}、部分 {counts['partial']}、改期 {counts['rescheduled']}、"
            f"待执行 {counts['pending']}、未送达 {counts['failed']}。"
        ),
    }


def _tool_pending_stops(context: dict[str, Any]) -> dict[str, Any]:
    pending = [stop for stop in context["stops"] if stop["state"] in {"unassigned", "rescheduled", "failed", "partial"}]
    return {
        "pending": pending,
        "count": len(pending),
        "summary": f"{len(pending)} 个站点未排入路线或存在回执/改期待处理。" if pending else "没有待处理站点。",
    }


def _tool_stop_context(context: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    if set(args) - {"stop_code"}:
        raise ReviewError("stop_context 只接受 stop_code 参数")
    stop_code = _text(args.get("stop_code"), 60).strip()
    if not stop_code:
        raise ReviewError("stop_context 需要本批内的站点编码")
    item = next((row for row in context["stops"] if row["code"] == stop_code), None)
    if item is None:
        raise ReviewError("该站点不在本次批次中，不能读取任意站点")
    return {
        **item,
        "summary": (
            f"{item['code']} {item['name']}（{item['demand_kg']}kg，{item['window']}，"
            f"优先级 {item['priority_label']}）；状态 {item['state_label']}，"
            f"归属 {item['team_code'] or '未排'}。"
        ),
    }


def _tool_dispatch_basis(context: dict[str, Any]) -> dict[str, Any]:
    counts = context["counts"]
    actions: list[str] = []
    if counts["unassigned"]:
        actions.append("未排站点必须先补录时长矩阵、加车/拆单或改期，不能直接按本次路线放行。")
    if counts["failed"] or counts["partial"]:
        actions.append("未送达或部分送达站点先核对回执与少送重量，补齐后再放行下一班。")
    if counts["rescheduled"]:
        actions.append("已改期站点需登记新时段，确认不与其他站点冲突后再排入后续路线。")
    if counts["problems"] == 0:
        actions.append("全部站点已排且无回执异常；仍需按路线前置条件核对时段、班次和载重。")
    return {
        "can_dispatch": counts["unassigned"] == 0
        and counts["failed"] == 0
        and counts["partial"] == 0
        and counts["rescheduled"] == 0,
        "assigned_count": counts["assigned"],
        "unassigned_count": counts["unassigned"],
        "actions": actions,
        "limits": LIMITS,
        "summary": (
            f"还有 {counts['unassigned']} 个未排、{counts['failed']} 个未送达、"
            f"{counts['partial']} 个部分送达、{counts['rescheduled']} 个已改期；不能直接放行。"
            if counts["problems"]
            else "站点全部已排且无回执异常；可进入放行前置条件复核。"
        ),
        "note": "能否放行由领域规则按站点状态和未排原因计算；模型只解释和起草建议。",
    }


def execute_tool(name: str, args: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    if name not in ALLOWED_TOOLS:
        raise ReviewError(f"未登记的工具：{name}")
    if not isinstance(args, dict):
        raise ReviewError("工具参数必须是对象")
    if name != "stop_context" and args:
        raise ReviewError(f"{name} 不接受参数")
    if name == "route_context":
        return _tool_route_context(context)
    if name == "pending_stops":
        return _tool_pending_stops(context)
    if name == "stop_context":
        return _tool_stop_context(context, args)
    if name == "dispatch_basis":
        return _tool_dispatch_basis(context)
    raise ReviewError(f"未登记的工具：{name}")


def _resolve_source(
    context: dict[str, Any],
    history: list[dict[str, Any]],
    source: str,
) -> tuple[str, str] | None:
    source = source.strip()
    if source == "summary":
        return "路线摘要", context["batch"]["code"]
    if source.startswith("metric:"):
        label = source.split(":", 1)[1]
        metric = next((item for item in context["metrics"] if item["label"] == label), None)
        if metric is None:
            return None
        return f"指标 · {label}", metric["value"]
    if source.startswith("stop:"):
        rest = source.split(":", 1)[1]
        if "." not in rest:
            return None
        stop_code, field = rest.split(".", 1)
        item = next((row for row in context["stops"] if row["code"] == stop_code), None)
        if item is None or field not in item:
            return None
        return f"站点 {item['code']} · {field}", str(item[field])
    if source.startswith("tool:"):
        try:
            step_no = int(source.split(":", 1)[1])
        except ValueError:
            return None
        step = next((item for item in history if int(item.get("step", 0)) == step_no), None)
        if step is None or step.get("error"):
            return None
        return f"工具 {step['tool']} 第 {step_no} 步", str(step.get("summary") or "")[:200]
    return None


def _normalize_citations(
    context: dict[str, Any],
    history: list[dict[str, Any]],
    raw: list[Citation],
) -> tuple[list[dict[str, str]], list[str]]:
    citations: list[dict[str, str]] = []
    dropped: list[str] = []
    seen: set[str] = set()
    for citation in raw:
        source = citation.source.strip()
        if not source or source in seen:
            continue
        resolved = _resolve_source(context, history, source)
        if resolved is None:
            dropped.append(source)
            continue
        label, value = resolved
        citations.append({"source": source, "label": label, "value": value})
        seen.add(source)
    return citations, dropped


SEVERITY_RANK = {"none": 0, "low": 1, "medium": 2, "high": 3}


def _floor_severity(counts: dict[str, Any]) -> str:
    if counts["unassigned"] or counts["failed"] or counts["partial"]:
        return "high"
    if counts["rescheduled"]:
        return "medium"
    return "none"


def _parse_judgment(
    payload: dict[str, Any],
    context: dict[str, Any],
    history: list[dict[str, Any]],
) -> dict[str, Any]:
    try:
        judgment = Judgment.model_validate(payload)
    except ValidationError as exc:
        raise ReviewError(f"模型判断字段不符合约定：{exc.errors()[0].get('msg', '校验失败')}") from None
    citations, dropped = _normalize_citations(context, history, judgment.citations)
    counts = context["counts"]
    floor = _floor_severity(counts)
    severity: str = judgment.severity
    if counts["problems"] and SEVERITY_RANK[severity] < SEVERITY_RANK[floor]:
        severity = floor
    uncertainties = [str(item)[:400] for item in judgment.uncertainties] + [f"来源未定位：{item}" for item in dropped]
    if counts["problems"]:
        note = f"本次有 {counts['unassigned']} 个未排、{counts['failed']} 个未送达、{counts['partial']} 个部分送达、{counts['rescheduled']} 个已改期"
        if not any("未排" in item or "未送达" in item or "改期" in item for item in uncertainties):
            uncertainties.append(note)
    if not any("联系人" in item or "手机号" in item or "收货真伪" in item for item in uncertainties):
        uncertainties.append(LIMITS)
    return {
        "severity": severity,
        "categories": [str(item)[:60] for item in judgment.categories],
        "rationale": judgment.rationale,
        "citations": citations,
        "uncertainties": uncertainties,
    }


def _parse_explanation(
    payload: dict[str, Any],
    context: dict[str, Any],
    history: list[dict[str, Any]],
) -> dict[str, Any]:
    try:
        explanation = Explanation.model_validate(payload)
    except ValidationError as exc:
        raise ReviewError(f"模型解释字段不符合约定：{exc.errors()[0].get('msg', '校验失败')}") from None
    citations, dropped = _normalize_citations(context, history, explanation.citations)
    counts = context["counts"]
    fact = (
        f"领域层结果：{counts['total']} 站，{counts['assigned']} 已排、{counts['unassigned']} 未排；"
        f"已送达 {counts['delivered']}、部分 {counts['partial']}、改期 {counts['rescheduled']}、"
        f"待执行 {counts['pending']}、未送达 {counts['failed']}。"
    )
    points = [fact] + [str(item)[:500] for item in explanation.points]
    uncertainty = explanation.uncertainty
    if dropped:
        uncertainty = (uncertainty + "；" if uncertainty else "") + f"来源未定位：{', '.join(dropped)}"
    if not uncertainty:
        uncertainty = LIMITS
    return {
        "summary": explanation.summary,
        "points": points,
        "citations": citations,
        "uncertainty": uncertainty,
    }


def _parse_memo(
    payload: dict[str, Any],
    context: dict[str, Any],
    history: list[dict[str, Any]],
) -> dict[str, Any]:
    try:
        memo = Memo.model_validate(payload)
    except ValidationError as exc:
        raise ReviewError(f"模型生成字段不符合约定：{exc.errors()[0].get('msg', '校验失败')}") from None
    citations, dropped = _normalize_citations(context, history, memo.citations)
    body = memo.body.strip()
    if not body:
        raise ReviewError("模型没有生成可保存的路线处置备忘录")
    counts = context["counts"]
    pending_notice = ""
    if counts["problems"]:
        pending_notice = (
            f"待核实：{counts['unassigned']} 个未排、{counts['failed']} 个未送达、"
            f"{counts['partial']} 个部分送达、{counts['rescheduled']} 个已改期；未处理前不要按本次路线放行。"
        )
        if pending_notice not in body:
            body = (body[: MAX_TEXT - len(pending_notice) - 2].rstrip() + "\n\n" + pending_notice).strip()
    boundary = f"复核边界：{LIMITS}"
    if boundary not in body:
        body = (body[: MAX_TEXT - len(boundary) - 2].rstrip() + "\n\n" + boundary).strip()
    return {
        "title": memo.title,
        "body": body,
        "citations": citations,
        "dropped_sources": dropped,
        "pending_notice": pending_notice,
        "saved_at": "",
        "edited_at": "",
    }


def run_review(
    detail: dict[str, Any], client: ModelClient, model_label: str = "", tool_executor: Callable[..., Any] | None = None
) -> dict[str, Any]:
    tool_call = tool_executor or execute_tool

    context = build_context(detail)
    first = tool_call("route_context", {}, context)
    history: list[dict[str, Any]] = [
        {
            "step": 1,
            "tool": "route_context",
            "args": {},
            "summary": first["quick_summary"],
            "result": first,
        }
    ]
    stop_reason = "step_limit"
    for step_no in range(2, MAX_STEPS + 1):
        try:
            raw = client.plan_trace(context, history)
            decision = PlanDecision.model_validate(raw)
        except ModelError:
            raise
        except ValidationError:
            stop_reason = "invalid_action"
            break
        if decision.action == "finish":
            stop_reason = "finished"
            history.append(
                {
                    "step": step_no,
                    "tool": "finish",
                    "args": {},
                    "summary": decision.reason or "模型判断资料已足够，结束规划",
                    "result": {},
                }
            )
            break
        key = (decision.action, json.dumps(decision.args, ensure_ascii=False, sort_keys=True))
        if any(
            item["tool"] == decision.action
            and json.dumps(item.get("args", {}), ensure_ascii=False, sort_keys=True) == key[1]
            for item in history
        ):
            stop_reason = "duplicate_action"
            history.append(
                {
                    "step": step_no,
                    "tool": decision.action,
                    "args": decision.args,
                    "error": "重复调用同一工具和参数，已停止",
                    "summary": "重复动作，已停止",
                }
            )
            break
        try:
            tool_result = tool_call(decision.action, decision.args, context)
        except ReviewError as exc:
            stop_reason = "tool_error"
            history.append(
                {
                    "step": step_no,
                    "tool": decision.action,
                    "args": decision.args,
                    "error": str(exc),
                    "summary": f"工具失败：{exc}",
                }
            )
            continue
        history.append(
            {
                "step": step_no,
                "tool": decision.action,
                "args": decision.args,
                "summary": str(tool_result.get("summary") or "工具返回结果"),
                "result": tool_result,
            }
        )
        stop_reason = "max_steps"
    if stop_reason == "step_limit":
        stop_reason = "max_steps"

    judgment = _parse_judgment(client.judge_trace(context, history), context, history)
    explanation = _parse_explanation(client.explain_trace(context, history, judgment), context, history)
    memo = _parse_memo(client.generate_memo(context, history, judgment, explanation), context, history)
    severity_label = {
        "none": "无风险",
        "low": "低风险",
        "medium": "中风险",
        "high": "高风险",
    }.get(judgment["severity"], judgment["severity"])
    counts = context["counts"]
    return {
        "mode": "route-review",
        "source_batch_id": context["batch_id"],
        "source_revision_id": context["revision"]["id"],
        "batch": context["batch"],
        "route_revision": context["revision"],
        "title": f"派发路线复核 · {context['batch']['code']}",
        "status": context["batch"]["status"],
        "revision": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "model_label": model_label,
        "sent_scope": {
            "fields": "批次/路线版本、站点时段/载重/优先级/状态、队伍载重与未排原因、工具返回",
            "excluded": "现场联系人、领队手机号、模型 Key、设置和原始表单",
        },
        "judgment": judgment,
        "explanation": explanation,
        "memo": memo,
        "tool_trace": history,
        "stop_reason": stop_reason,
        "severity_label": severity_label,
        "counts": counts,
        "summary": f"{severity_label} · {judgment['rationale'][:80]}",
    }


def review_markdown(review: dict[str, Any]) -> str:
    result = review.get("result") or {}
    memo = result.get("memo") or {}
    judgment = result.get("judgment") or {}
    explanation = result.get("explanation") or {}
    lines = [
        f"# {memo.get('title', '路线处置备忘录')}",
        "",
        f"- 批次：{result.get('source_batch_id', '')}",
        f"- 路线版本：{result.get('source_revision_id', '')}",
        f"- 判断：{result.get('severity_label', '')}",
        f"- 批次状态：{result.get('status', '')}",
        "",
        "## 判断",
        "",
        str(judgment.get("rationale", "")),
        "",
    ]
    for item in judgment.get("uncertainties", []):
        lines.append(f"- 待核实：{item}")
    lines += ["", "### 判断引用", ""]
    for item in judgment.get("citations", []):
        lines.append(f"- `{item['source']}` · {item['label']}：{item['value']}")
    lines += ["", "## 解释", "", str(explanation.get("summary", "")), ""]
    for item in explanation.get("points", []):
        lines.append(f"- {item}")
    if explanation.get("uncertainty"):
        lines += ["", f"待核实：{explanation['uncertainty']}"]
    lines += ["", "## 工具轨迹", "", "| 步 | 工具 | 返回摘要 | 错误 |", "| --- | --- | --- | --- |"]
    for step in result.get("tool_trace", []):
        lines.append(
            f"| {step.get('step', '')} | `{step.get('tool', '')}` | "
            f"{str(step.get('summary', '')).replace('|', '/')} | {str(step.get('error', '') or '').replace('|', '/')} |"
        )
    lines += ["", "## 路线处置备忘录", "", str(memo.get("body", "")), ""]
    if memo.get("edited_at"):
        lines.append(f"最后编辑：{memo['edited_at']}")
    return "\n".join(lines).rstrip() + "\n"


__all__ = [
    "ALLOWED_TOOLS",
    "Citation",
    "Explanation",
    "Judgment",
    "Memo",
    "PlanDecision",
    "ReviewError",
    "build_context",
    "execute_tool",
    "review_markdown",
    "run_review",
]
