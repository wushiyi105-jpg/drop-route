"""AI 派发路线复核：上下文隔离、风险下限、工具轨迹与 Web 存取/冲突/导出。"""

import json
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from drop_route.adapters import db
from drop_route.app import service
from drop_route.app.ai_review import build_context, run_review
from drop_route.iface import web
from drop_route.iface.settings_store import SettingsStore


def _fp() -> str:
    from drop_route.iface import web
    return web.review_task.config_fingerprint(web.settings_store.ai_config() or {})


class FakeReviewModel:
    """按上下文驱动规划；不触网，返回符合约定的判断/解释/备忘录。"""

    def plan_trace(self, context: dict, history: list[dict]) -> dict:
        tools = [step["tool"] for step in history]
        if "pending_stops" not in tools and context["counts"]["problems"]:
            return {"action": "pending_stops", "args": {}, "reason": "有待处理站点"}
        pending = [
            stop for stop in context["stops"] if stop["state"] in {"unassigned", "rescheduled", "failed", "partial"}
        ]
        if "stop_context" not in tools and pending:
            first = pending[0]
            return {
                "action": "stop_context",
                "args": {"stop_code": first["code"]},
                "reason": "核对一条站点",
            }
        if "dispatch_basis" not in tools:
            return {"action": "dispatch_basis", "args": {}, "reason": "核对放行依据"}
        return {"action": "finish", "args": {}, "reason": "资料足够"}

    def judge_trace(self, context: dict, history: list[dict]) -> dict:
        counts = context["counts"]
        if counts["unassigned"] or counts["failed"] or counts["partial"]:
            severity = "high"
        elif counts["rescheduled"]:
            severity = "medium"
        else:
            severity = "none"
        return {
            "severity": severity,
            "categories": ["路线复核"],
            "rationale": f"{counts['unassigned']} 站未排，{counts['partial']} 部分送达，{counts['rescheduled']} 已改期。",
            "citations": [
                {"source": "summary", "label": "路线摘要", "value": context["batch"]["code"]},
                {"source": "metric:未排", "label": "未排", "value": str(counts["unassigned"])},
            ],
            "uncertainties": [],
        }

    def explain_trace(self, context: dict, history: list[dict], judgment: dict) -> dict:
        return {
            "summary": "按站点时段、载重与回执状态复核本次派发路线。",
            "points": ["领域层已统计站点总数、已排/未排和各类回执状态。"],
            "citations": [{"source": "summary", "label": "路线摘要", "value": context["batch"]["code"]}],
            "uncertainty": "",
        }

    def generate_memo(self, context: dict, history: list[dict], judgment: dict, explanation: dict) -> dict:
        return {
            "title": f"路线处置备忘录 · {context['batch']['code']}",
            "body": "当前路线状态见站点清单。\n放行前先处理未排与回执异常站点。",
            "citations": [],
        }


def _batch_id() -> str:
    batch = db.get_batch()
    assert batch is not None
    return batch["id"]


def test_context_excludes_contact_and_leader_phone():
    detail = service.batch_detail(_batch_id())
    context = build_context(detail)
    serialized = json.dumps(context, ensure_ascii=False)
    assert "leader_phone" not in serialized
    assert "contact" not in serialized
    assert "13800001001" not in serialized
    assert context["counts"]["total"] == 12
    assert context["counts"]["assigned"] == 9
    assert context["counts"]["unassigned"] == 3


def test_problem_branch_floor_high_and_trace_reads_tools():
    result = run_review(service.batch_detail(_batch_id()), FakeReviewModel(), "fake-model")
    assert result["judgment"]["severity"] == "high"
    tools = [step["tool"] for step in result["tool_trace"]]
    assert tools[0] == "route_context"
    assert "pending_stops" in tools
    assert "stop_context" in tools
    assert "dispatch_basis" in tools
    assert result["stop_reason"] == "finished"
    assert "复核边界" in result["memo"]["body"]
    assert result["counts"]["problems"] >= 1


def _clean_detail() -> dict:
    return {
        "batch": {
            "id": "B-1",
            "code": "DR-CLEAN",
            "name": "干净批次",
            "dispatch_date": "2026-12-01",
            "depot_name": "城南仓",
            "status": "dispatching",
        },
        "revision": {"id": "R-001", "revision_no": 1, "status": "confirmed", "strategy": "priority", "notes": ""},
        "teams": [
            {
                "id": "T1",
                "team_code": "T1",
                "team_name": "一队",
                "vehicle": "货车",
                "capacity_kg": 400,
                "load_kg": 0,
                "remaining_kg": 400,
                "shift_start": "08:00",
                "shift_end": "12:00",
                "stop_count": 0,
            }
        ],
        "stops": [],
        "totals": {
            "stops": 0,
            "assigned_stops": 0,
            "unassigned_stops": 0,
            "delivered": 0,
            "partial": 0,
            "rescheduled": 0,
            "pending": 0,
            "failed": 0,
        },
    }


def test_clean_synthetic_detail_stays_none():
    clean_detail = _clean_detail()
    result = run_review(clean_detail, FakeReviewModel(), "fake-model")
    assert result["judgment"]["severity"] == "none"
    assert result["counts"]["problems"] == 0


class ObservationPlanner(FakeReviewModel):
    """同一个决策器，只读上一步工具 observation 决定下一步。"""

    def plan_trace(self, context: dict, history: list[dict]) -> dict:
        observation = history[-1].get("result") or {}
        counts = observation.get("counts") or {}
        if counts.get("problems"):
            return {"action": "pending_stops", "args": {}, "reason": "先看异常站点"}
        return {"action": "finish", "args": {}, "reason": "没有待处理站点"}


def test_same_planner_changes_action_when_observation_changes():
    problem = run_review(service.batch_detail(_batch_id()), ObservationPlanner(), "fake-model")
    clean = run_review(_clean_detail(), ObservationPlanner(), "fake-model")
    problem_tools = [step["tool"] for step in problem["tool_trace"]]
    clean_tools = [step["tool"] for step in clean["tool_trace"]]
    assert problem_tools[:2] == ["route_context", "pending_stops"]
    assert clean_tools[:2] == ["route_context", "finish"]
    assert problem_tools != clean_tools


def _client(tmp_path, monkeypatch):
    store = SettingsStore(tmp_path / "settings.json")
    store.save_ai("https://example.com/v1", "fake-model", "sk-test-1234")
    monkeypatch.setattr(web, "settings_store", store)
    monkeypatch.setattr(web, "build_model_client", lambda config: FakeReviewModel())
    return TestClient(web.app, follow_redirects=False)


def test_web_review_flow_save_conflict_recover_and_export(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    batch_id = _batch_id()

    consent = client.get(f"/app/batches/{batch_id}/ai-review")
    assert consent.status_code == 200
    assert "开始 AI 复核" in consent.text

    launched = client.post(f"/app/batches/{batch_id}/ai-review", data={"confirm": "yes", "config_fingerprint": _fp()})
    assert launched.status_code == 303, launched.text
    review_id = launched.headers["location"].rsplit("/", 1)[-1]

    page = client.get(f"/app/reviews/{review_id}")
    assert page.status_code == 200
    assert "路线处置备忘录" in page.text
    assert "未排" in page.text

    saved = client.post(f"/app/reviews/{review_id}/memo", data={"revision": "1", "memo_body": "已核对的备忘录正文。"})
    assert saved.status_code == 200, saved.text
    assert "备忘录已保存" in saved.text

    stale = client.post(f"/app/reviews/{review_id}/memo", data={"revision": "1", "memo_body": "保留输入的冲突正文。"})
    assert stale.status_code == 409
    assert "保留输入的冲突正文。" in stale.text
    assert "第 2 版" in stale.text

    recovered = client.post(
        f"/app/reviews/{review_id}/memo", data={"revision": "2", "memo_body": "恢复后重新保存的正文。"}
    )
    assert recovered.status_code == 200

    markdown = client.get(f"/app/reviews/{review_id}.md")
    assert markdown.status_code == 200
    assert "路线处置备忘录" in markdown.text
    assert "恢复后重新保存的正文。" in markdown.text
    assert batch_id in markdown.text


class FeedbackModel(FakeReviewModel):
    """同一批次里按上一步工具的真实返回或错误改选动作。"""

    def plan_trace(self, context, history):
        last = history[-1]
        if last["tool"] == "route_context":
            return {"action": "pending_stops", "args": {}, "reason": "先读待处理站点"}
        if last["tool"] == "pending_stops":
            if last.get("error"):
                return {"action": "dispatch_basis", "args": {}, "reason": "站点清单读取失败，改看派发依据"}
            pending = last.get("result", {}).get("pending") or []
            if pending:
                return {
                    "action": "stop_context",
                    "args": {"stop_code": pending[0]["code"]},
                    "reason": "读到待处理站点，核对第一个",
                }
            return {"action": "dispatch_basis", "args": {}, "reason": "工具返回无待处理站点，改看派发依据"}
        return {"action": "finish", "args": {}, "reason": "资料足够"}


def test_same_planner_branches_on_controlled_tool_result(monkeypatch):
    import drop_route.app.ai_review as review_mod

    detail = service.batch_detail(_batch_id())
    real = review_mod.execute_tool
    mode = {"value": "dirty"}

    def controlled(name, args, context):
        if name == "pending_stops":
            if mode["value"] == "error":
                raise review_mod.ReviewError("待处理站点暂时不可读")
            if mode["value"] == "clean":
                return {"pending": [], "count": 0, "summary": "没有待处理站点。"}
        return real(name, args, context)

    monkeypatch.setattr(review_mod, "execute_tool", controlled)
    model = FeedbackModel()

    dirty = run_review(detail, model, "fake-model")
    assert dirty["tool_trace"][1]["tool"] == "pending_stops"
    assert dirty["tool_trace"][2]["tool"] == "stop_context"
    assert dirty["tool_trace"][2]["args"]["stop_code"] == dirty["tool_trace"][1]["result"]["pending"][0]["code"]

    mode["value"] = "clean"
    clean = run_review(detail, model, "fake-model")
    assert clean["tool_trace"][1]["result"]["count"] == 0
    assert clean["tool_trace"][2]["tool"] == "dispatch_basis"

    mode["value"] = "error"
    failed = run_review(detail, model, "fake-model")
    assert "不可读" in failed["tool_trace"][1]["error"]
    assert failed["tool_trace"][2]["tool"] == "dispatch_basis"

def test_concurrent_memo_save_same_revision_only_one_wins():
    review_id = db.save_review({"source_batch_id": "b", "source_revision_id": "r", "memo": {"title": "t", "body": "b"}})

    def save(body: str) -> str:
        try:
            db.update_review(review_id, 1, body, "2026-12-03T00:00:00+00:00")
            return "ok"
        except db.ReviewConflict:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(save, ["first", "second"]))
    assert sorted(results) == ["conflict", "ok"]
    latest = db.get_review(review_id)
    assert latest is not None
    assert latest["revision"] == 2
    assert latest["result"]["memo"]["body"] in ("first", "second")
