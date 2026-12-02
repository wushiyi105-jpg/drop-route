"""Local OpenAI-compatible test double for Drop Route v0.1.4 evidence only.

It is NOT a language model. It exercises the real HTTP adapter, tool planning,
judgment, explanation, memo save and revision-conflict paths without a key.
"""

from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def _pending_stops(context: dict) -> list[dict]:
    return [
        stop for stop in context.get("stops", [])
        if stop.get("state") in {"unassigned", "rescheduled", "failed", "partial"}
    ]


def _review_response(system: str, payload: dict) -> dict | None:
    if "Drop Route 复核规划" in system:
        history = payload.get("history") or []
        context = payload.get("context") or {}
        counts = context.get("counts") or {}
        tools = [step.get("tool") for step in history]
        if "pending_stops" not in tools and counts.get("problems", 0):
            action = "pending_stops"
            args: dict[str, object] = {}
        elif "stop_context" not in tools and _pending_stops(context):
            first = _pending_stops(context)[0]
            action = "stop_context"
            args = {"stop_code": first["code"]}
        elif "dispatch_basis" not in tools:
            action = "dispatch_basis"
            args = {}
        else:
            action = "finish"
            args = {}
        return {"action": action, "args": args, "reason": "根据上一步真实返回继续"}

    if "Drop Route 复核判断" in system:
        context = payload.get("context") or {}
        counts = context.get("counts") or {}
        if counts.get("unassigned") or counts.get("failed") or counts.get("partial"):
            severity = "high"
        elif counts.get("rescheduled"):
            severity = "medium"
        else:
            severity = "none"
        return {
            "severity": severity,
            "categories": ["路线复核"],
            "rationale": (
                f"站点共 {counts.get('total', 0)} 个，已排 {counts.get('assigned', 0)}，"
                f"未排 {counts.get('unassigned', 0)}；已送达 {counts.get('delivered', 0)}，"
                f"部分 {counts.get('partial', 0)}，改期 {counts.get('rescheduled', 0)}，"
                f"待执行 {counts.get('pending', 0)}，未送达 {counts.get('failed', 0)}。"
                + (
                    "存在未排或回执异常站点，未处理前不要按本次路线放行。"
                    if counts.get("problems", 0)
                    else "站点全部已排且无回执异常，可进入放行前置条件复核。"
                )
            ),
            "citations": [
                {"source": "summary", "label": "路线摘要", "value": context.get("batch", {}).get("code", "")},
                {"source": "metric:未排", "label": "未排", "value": str(counts.get("unassigned", 0))},
                {"source": "tool:2", "label": "待处理站点工具"},
            ],
            "uncertainties": ["现场联系方式与收货真伪不在本次复核范围内"],
        }

    if "Drop Route 复核解释" in system:
        context = payload.get("context") or {}
        counts = context.get("counts") or {}
        return {
            "summary": "路线状态由领域层按站点时段、载重、优先级和回执状态计算；未排站点先补录时长/加车或改期。",
            "points": [
                f"站点 {counts.get('total', 0)} 个，已排 {counts.get('assigned', 0)}，未排 {counts.get('unassigned', 0)}；"
                f"已送达 {counts.get('delivered', 0)}、部分 {counts.get('partial', 0)}、"
                f"改期 {counts.get('rescheduled', 0)}、待执行 {counts.get('pending', 0)}、未送达 {counts.get('failed', 0)}。",
                "放行前先处理未排与回执异常站点；通过前置条件复核后再登记下一班路线。",
            ],
            "citations": [{"source": "summary", "label": "路线摘要", "value": context.get("batch", {}).get("code", "")}],
            "uncertainty": "",
        }

    if "Drop Route 复核备忘录生成" in system:
        context = payload.get("context") or {}
        counts = context.get("counts") or {}
        return {
            "title": "路线处置备忘录（草稿）",
            "body": (
                f"一、当前路线状态：站点 {counts.get('total', 0)} 个，已排 {counts.get('assigned', 0)}，"
                f"未排 {counts.get('unassigned', 0)}；回执 {counts.get('delivered')} 送达、"
                f"{counts.get('partial')} 部分、{counts.get('rescheduled')} 改期。\n"
                "二、放行前必须先处理：未排站点补录时长矩阵、加车/拆单或改期；未送达与部分送达先核对回执与少送重量。\n"
                "三、交接给下一班：领队出发前逐站核对时段、载重和归属队伍，异常站点暂缓发车。\n"
                "四、边界：只核对本次公开业务字段，不包含现场联系方式核验和收货真伪承诺。"
            ),
            "citations": [{"source": "metric:未排", "label": "未排"}],
        }
    return None


class Handler(BaseHTTPRequestHandler):
    server_version = "DropRouteLocalStub/0.0"
    log_path: Path | None = None

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
            messages = payload.get("messages") or []
            system = next((m.get("content", "") for m in messages if m.get("role") == "system"), "")
            user = next((m.get("content", "") for m in reversed(messages) if m.get("role") == "user"), "")
        except (json.JSONDecodeError, AttributeError):
            self.send_error(400, "bad json")
            return
        if "只回复 ok" in user:
            content = "ok"
        else:
            try:
                review = _review_response(system, json.loads(user))
            except (json.JSONDecodeError, AttributeError):
                review = None
            content = json.dumps(
                review if review is not None else {"fields": {}, "missing": [], "notes": []},
                ensure_ascii=False,
            )
        body = json.dumps({"choices": [{"message": {"content": content}}]}, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        if self.log_path:
            with self.log_path.open("a", encoding="utf-8") as out:
                out.write(json.dumps({"user": user, "returned": json.loads(content)}, ensure_ascii=False) + "\n")

    def log_message(self, format: str, *args: object) -> None:
        return


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8799)
    parser.add_argument("--log", default="")
    args = parser.parse_args()
    Handler.log_path = Path(args.log) if args.log else None
    if Handler.log_path:
        Handler.log_path.parent.mkdir(parents=True, exist_ok=True)
        Handler.log_path.write_text("", encoding="utf-8")
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
