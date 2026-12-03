import re

from drop_route.adapters import db
from drop_route.app.assistant import redact_contacts
from drop_route.iface import web


def test_public_and_workbench_pages(client):
    for path in ["/", "/app", "/app/batches", "/app/batches/B-001", "/app/stops", "/app/stops/S-001", "/app/stops/S-003", "/app/stops/S-004", "/app/routes", "/app/routes/R-003", "/app/teams", "/app/teams/T-01", "/app/receipts", "/app/exports", "/app/assistant", "/app/settings", "/app/settings/ai", "/app/me", "/help", "/legacy", "/app/records"]:
        response = client.get(path)
        assert response.status_code == 200, path
    assert "今天派发" in client.get("/app").text
    assert "未排" in client.get("/app").text
    assert "S-012" in client.get("/app/routes/R-003").text


def test_health_and_export_headers(client):
    health = client.get("/health").json()
    assert health["status"] == "ok"
    assert health["version"] == "0.1.13"
    assert health["assigned"] == 9
    csv_response = client.get("/app/exports/route-plan.csv")
    assert csv_response.status_code == 200
    assert "attachment" in csv_response.headers["content-disposition"]
    assert "未排" in csv_response.text
    assert client.get("/app/exports/nope.csv").status_code == 404


def test_plan_confirm_receipt_and_reschedule(client):
    response = client.post("/app/batches/B-001/plan", data={"base_revision": "3", "strategy": "priority"}, follow_redirects=False)
    assert response.status_code == 303
    revision_id = response.headers["location"].split("/")[-1].split("?")[0]
    assert revision_id == "R-004"
    draft = client.get(f"/app/routes/{revision_id}")
    assert draft.status_code == 200
    assert "草案待确认" in draft.text
    confirmed = client.post(f"/app/routes/{revision_id}/confirm", data={"base_revision": "4"}, follow_redirects=False)
    assert confirmed.status_code == 303
    assert db.get_batch("B-001")["revision"] == 5
    receipt = client.post("/app/stops/S-005/receipt", data={
        "base_revision": "5", "status": "delivered", "delivered_kg": "80",
        "note": "现场签收", "recorded_by": "测试调度",
    }, follow_redirects=False)
    assert receipt.status_code == 303
    stop = client.get("/app/stops/S-005").text
    assert "现场签收" in stop
    rescheduled = client.post("/app/stops/S-009/reschedule", data={
        "base_revision": "6", "reschedule_to": "2026-12-02 09:00-11:00", "note": "门岗临时封路",
    }, follow_redirects=False)
    assert rescheduled.status_code == 303
    assert "2026-12-02 09:00-11:00" in client.get("/app/stops/S-009").text


def test_stale_write_returns_409_without_mutation(client):
    before = db.get_batch("B-001")["revision"]
    response = client.post("/app/stops/S-008/receipt", data={
        "base_revision": "0", "status": "delivered", "delivered_kg": "120",
    }, follow_redirects=False)
    assert response.status_code == 409
    assert "版本冲突" in response.text
    assert db.get_batch("B-001")["revision"] == before


def test_add_stop_and_replan_includes_it(client):
    response = client.post("/app/batches/B-001/stops/new", data={
        "base_revision": "3", "name": "新桥东门", "address": "新桥路 100 号东门",
        "window_start": "08:00", "window_end": "09:00", "demand_kg": "20",
        "priority": "高", "contact": "值班台 · 021-****9999", "note": "东门进",
    }, follow_redirects=False)
    assert response.status_code == 303
    assert "/app/stops/S-013" in response.headers["location"]
    page = client.get("/app/stops/S-013")
    assert page.status_code == 200
    assert "新桥东门" in page.text
    assert "尚未排入当前版本" in page.text
    batch_page = client.get("/app/batches/B-001")
    assert "尚未排入当前版本" in batch_page.text
    replan = client.post("/app/batches/B-001/plan", data={"base_revision": "4", "strategy": "window"}, follow_redirects=False)
    assert replan.status_code == 303
    assert "S-013" in client.get(replan.headers["location"].split("?")[0]).text


def test_invalid_stop_form_is_400(client):
    response = client.post("/app/batches/B-001/stops/new", data={
        "base_revision": "3", "name": "测试站", "address": "长地址测试",
        "window_start": "09:00", "window_end": "08:00", "demand_kg": "0", "priority": "高",
    })
    assert response.status_code == 400
    assert "时段结束必须晚于开始" in response.text


class FakeModel:
    def __init__(self, fields, fail=False):
        self.fields = fields
        self.fail = fail
        self.seen = ""

    def propose_fields(self, text: str, task: str = "stop"):
        self.seen = text
        if self.fail:
            raise web.ModelError("timeout", "模型请求超过 20 秒")
        return {"fields": self.fields, "missing": [], "notes": ["需人工核对时段"]}

    def test_connection(self):
        return None


def test_assistant_redacts_contact_and_proposes_fields(client, monkeypatch):
    store = web.settings_store
    store.save_ai("https://example.com/v1", "fake-model", "sk-test-1234")
    fake = FakeModel({"name": "晨光里社区", "address": "晨光路 18 号", "window_start": "08:00", "window_end": "09:30", "demand_kg": "110", "priority": "高", "contact": "值班台 13800001001"})
    monkeypatch.setattr(web, "build_model_client", lambda config: fake)
    response = client.post("/app/assistant", data={"text": "晨光里 13800001001 明早八点到九点半 110kg"})
    assert response.status_code == 200
    assert "待人工核对" in response.text
    assert "13800001001" not in fake.seen
    assert "[联系方式已移除]" in fake.seen
    match = re.search(r"stops/new\?draft=([0-9a-f]+)", response.text)
    assert match
    draft_page = client.get(f"/app/batches/B-001/stops/new?draft={match.group(1)}")
    assert "晨光里社区" in draft_page.text


def test_assistant_failure_keeps_original_text(client, monkeypatch):
    web.settings_store.save_ai("https://example.com/v1", "fake-model", "sk-test-1234")
    monkeypatch.setattr(web, "build_model_client", lambda config: FakeModel({}, fail=True))
    text = "这是不能丢的原始备注"
    response = client.post("/app/assistant", data={"text": text})
    assert response.status_code == 200
    assert text in response.text
    assert "模型请求超过 20 秒" in response.text


def test_unconfigured_assistant_does_not_fake_success(client):
    response = client.post("/app/assistant", data={"text": "没有模型的原文"})
    assert response.status_code == 200
    assert "尚未保存完整的 Base URL" in response.text
    assert "没有模型的原文" in response.text


def test_contact_redaction_helper():
    assert "13800001001" not in redact_contacts("电话 13800001001")
    assert "a@b.com" not in redact_contacts("邮箱 a@b.com")


def test_legacy_run_and_record(client):
    response = client.post("/legacy/run", data={
        "stops": "stop,window,kg,priority\nA,08:00-10:00,10,高\nB,08:00-10:00,20,高",
        "teams": "team,cap,start,end\nT1,25,08:00,12:00",
    }, follow_redirects=False)
    assert response.status_code == 303
    location = response.headers["location"]
    assert location.startswith("/app/records/")
    record = client.get(location)
    assert record.status_code == 200
    assert "旧版配送路线" in record.text
    assert client.get(location + ".csv").status_code == 200
    assert client.get(location + ".md").status_code == 200


def test_settings_save_encrypts_key(client):
    response = client.post("/app/settings/ai", data={
        "base_url": "https://example.com/v1", "model": "fake-model", "api_key": "sk-test-5678",
    }, follow_redirects=False)
    assert response.status_code == 303
    page = client.get("/app/settings/ai").text
    assert "••••5678" in page
    assert "sk-test-5678" not in page
    assert "已配置" in page


def test_settings_save_banner_and_refresh(client):
    response = client.post("/app/settings", data={"display_name": "手机调度", "unit": "箱"}, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/app/settings?saved=1"
    saved = client.get("/app/settings?saved=1")
    assert "设置已保存。" in saved.text
    assert 'role="status"' in saved.text
    assert 'value="手机调度"' in saved.text
    assert 'value="箱"' in saved.text
    refreshed = client.get("/app/settings")
    assert "设置已保存。" not in refreshed.text
    assert 'value="手机调度"' in refreshed.text
    assert 'value="箱"' in refreshed.text
