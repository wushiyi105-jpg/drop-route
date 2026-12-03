"""复核任务：检查点重放、取消、幂等、并发、预算与任务页。"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from test_ai_review import FakeReviewModel, _batch_id

from drop_route.app import ai_review as review_mod
from drop_route.app import review_task, service
from drop_route.iface import web
from drop_route.iface.settings_store import SettingsStore
from drop_route.ports.model_client import ModelError


def _fp() -> str:
    from drop_route.iface import web
    return web.review_task.config_fingerprint(web.settings_store.ai_config() or {})

CONFIG = {"base_url": "https://api.example.com/v1", "model": "fake-model", "api_key": "sk-test"}


class FlakyModel(FakeReviewModel):
    def __init__(self, fail_times: int = 1) -> None:
        self.fail_times = fail_times
        self.plan_calls = 0

    def plan_trace(self, context, history):
        self.plan_calls += 1
        if self.plan_calls <= self.fail_times:
            raise ModelError("timeout", "模型请求超时")
        return super().plan_trace(context, history)


class CountingModel(FakeReviewModel):
    def __init__(self) -> None:
        self.calls = 0

    def plan_trace(self, context, history):
        self.calls += 1
        return super().plan_trace(context, history)

    def judge_trace(self, context, history):
        self.calls += 1
        return super().judge_trace(context, history)

    def explain_trace(self, context, history, judgment):
        self.calls += 1
        return super().explain_trace(context, history, judgment)

    def generate_memo(self, context, history, judgment, explanation):
        self.calls += 1
        return super().generate_memo(context, history, judgment, explanation)


def _detail() -> dict:
    detail = service.batch_detail(_batch_id())
    assert detail is not None
    return detail


def _drive(state: dict, detail: dict, client) -> dict:
    state = review_task.drive(state, detail, client, CONFIG, review_task.save_task)
    expected = int(state["version"])
    state["version"] = expected + 1
    review_task.save_task(state, expected)
    return state


def _task(key: str) -> dict:
    detail = _detail()
    revision = detail["revision"]["id"]
    state = review_task.new_task(detail["batch"], CONFIG, key, revision)
    created, _ = review_task.create_task(state)
    return created


def test_failure_resumes_without_replaying_finished_tool(monkeypatch):
    detail = _detail()
    executed: list[str] = []
    real = review_mod.execute_tool

    def spy(name, args, context):
        executed.append(name)
        return real(name, args, context)

    monkeypatch.setattr(review_mod, "execute_tool", spy)
    model = FlakyModel(fail_times=1)
    state = _task("resume-key")
    state = _drive(state, detail, model)
    assert state["status"] == "paused"
    assert executed == ["route_context"]

    state = review_task.resume_task(state)
    state = _drive(state, detail, model)
    assert state["status"] == "done"
    assert executed.count("route_context") == 1
    assert model.plan_calls > 2


def test_cancel_stops_before_next_call():
    detail = _detail()
    state = _task("cancel-key")
    state = _drive(state, detail, FlakyModel(fail_times=1))
    cancelled = review_task.cancel_task(state, int(state["version"]))
    model = CountingModel()
    after = _drive(cancelled, detail, model)
    assert after["status"] == "cancelled"
    assert model.calls == 0


def test_idempotency_key_reuses_task():
    first = _task("same-key")
    detail = _detail()
    again, is_new = review_task.create_task(
        review_task.new_task(detail["batch"], CONFIG, "same-key", detail["revision"]["id"])
    )
    assert is_new is False
    assert again["task_id"] == first["task_id"]


def test_concurrent_checkpoint_single_writer():
    detail = _detail()
    state = _task("concurrent-key")
    state = review_task.drive(state, detail, FlakyModel(fail_times=1), CONFIG, review_task.save_task)
    expected = int(state["version"])

    def write(mark: str):
        copy = json.loads(json.dumps(state))
        copy["last_error"] = mark
        copy["version"] = expected + 1
        try:
            review_task.save_task(copy, expected)
            return "ok"
        except review_task.TaskConflict:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(write, ["a", "b"])) == ["conflict", "ok"]


def test_budget_stops_before_model_call():
    detail = _detail()
    state = _task("budget-key")
    state["model_calls"] = review_task.MAX_MODEL_CALLS
    model = CountingModel()
    state = _drive(state, detail, model)
    assert state["status"] == "paused"
    assert model.calls == 0


def test_web_paused_task_page_shows_destination_and_recovers(tmp_path, monkeypatch):
    store = SettingsStore(tmp_path / "settings.json")
    store.save_ai("https://api.example.com/v1", "fake-model", "sk-test-1234")
    monkeypatch.setattr(web, "settings_store", store)

    planner = FlakyModel(fail_times=1)

    class PausedThenOk(FakeReviewModel):
        def plan_trace(self, context, history):
            if planner.plan_calls < 1:
                planner.plan_calls += 1
                raise ModelError("timeout", "模型请求超时")
            return super().plan_trace(context, history)

    monkeypatch.setattr(web, "build_model_client", lambda config: PausedThenOk())
    client = TestClient(web.app, follow_redirects=False)
    batch_id = _batch_id()

    started = client.post(f"/app/batches/{batch_id}/ai-review", data={"confirm": "yes", "config_fingerprint": _fp()})
    assert started.status_code == 303
    location = started.headers["location"]
    assert "/app/review-tasks/" in location

    page = client.get(location)
    assert page.status_code == 200
    assert "本次请求目的地" in page.text
    assert "api.example.com" in page.text
    assert "复核已暂停" in page.text

    resumed = client.post(f"{location}/resume")
    assert resumed.status_code == 303
    result = client.get(resumed.headers["location"])
    assert result.status_code == 200


class FailAlways(FakeReviewModel):
    def plan_trace(self, context, history):
        raise ModelError("timeout", "模型请求超时")


class RecoverAfterOne(FakeReviewModel):
    def __init__(self) -> None:
        self.failed = False

    def plan_trace(self, context, history):
        if not self.failed:
            self.failed = True
            raise ModelError("timeout", "模型请求超时")
        return super().plan_trace(context, history)


def _web_client(tmp_path, monkeypatch, holder):
    store = SettingsStore(tmp_path / "settings.json")
    store.save_ai(CONFIG["base_url"], CONFIG["model"], CONFIG["api_key"])
    monkeypatch.setattr(web, "settings_store", store)
    monkeypatch.setattr(web, "build_model_client", lambda config: holder["model"])
    return TestClient(web.app, follow_redirects=False)


def test_web_resume_finishes_and_saves_review(tmp_path, monkeypatch):
    holder = {"model": RecoverAfterOne()}
    client = _web_client(tmp_path, monkeypatch, holder)
    batch_id = _batch_id()

    consent = client.get(f"/app/batches/{batch_id}/ai-review")
    assert consent.status_code == 200
    assert "本次请求目的地" in consent.text
    assert "api.example.com" in consent.text

    started = client.post(f"/app/batches/{batch_id}/ai-review", data={"confirm": "yes", "config_fingerprint": _fp()})
    assert started.status_code == 303
    location = started.headers["location"]
    assert "/app/review-tasks/" in location
    page = client.get(location)
    assert page.status_code == 200
    assert "复核已暂停" in page.text

    resumed = client.post(f"{location}/resume")
    assert resumed.status_code == 303
    state = review_task.get_task(location.rsplit("/", 1)[-1])
    assert state is not None and state["status"] == "done", state and state.get("last_error")
    assert state["review_id"]
    assert client.get(f"/app/reviews/{state['review_id']}").status_code == 200


def test_web_cancel_advance_reconfirm_and_missing(tmp_path, monkeypatch):
    holder = {"model": FailAlways()}
    client = _web_client(tmp_path, monkeypatch, holder)
    started = client.post(f"/app/batches/{_batch_id()}/ai-review", data={"confirm": "yes", "config_fingerprint": _fp()})
    task_id = started.headers["location"].rsplit("/", 1)[-1]

    assert client.post(f"/app/review-tasks/{task_id}/advance").status_code == 303
    assert review_task.get_task(task_id)["status"] == "paused"
    assert client.post(f"/app/review-tasks/{task_id}/cancel").status_code == 303
    assert review_task.get_task(task_id)["status"] == "cancelled"
    client.post(f"/app/review-tasks/{task_id}/advance")

    store = web.settings_store
    store.save_ai("https://other.example.com/v1", "other-model", "sk-test")
    mismatch = client.post(f"/app/review-tasks/{task_id}/resume")
    assert mismatch.status_code == 409
    assert "模型目的地或模型名已改变" in mismatch.text
    assert client.post(f"/app/review-tasks/{task_id}/reconfirm").status_code == 303

    assert client.get("/app/review-tasks/T-NOPE").status_code == 404
    assert client.post("/app/review-tasks/T-NOPE/advance").status_code == 303
    assert client.post("/app/review-tasks/T-NOPE/cancel").status_code == 303
    assert client.post("/app/review-tasks/T-NOPE/resume").status_code == 303
    assert client.post("/app/review-tasks/T-NOPE/reconfirm").status_code == 303


def test_advance_marks_task_stale(tmp_path, monkeypatch):
    holder = {"model": FailAlways()}
    client = _web_client(tmp_path, monkeypatch, holder)
    detail = _detail()
    state = review_task.new_task(detail["batch"], CONFIG, "stale-key", "old-revision-id")
    created, _ = review_task.create_task(state)
    response = client.post(f"/app/review-tasks/{created['task_id']}/advance")
    assert response.status_code == 303
    assert review_task.get_task(created["task_id"])["status"] == "stale"
