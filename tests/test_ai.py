import httpx
import pytest

from drop_route.adapters.model_api import OpenAICompatibleClient
from drop_route.app.assistant import generate_draft, redact_contacts
from drop_route.ports.model_client import ModelError


class FakeModel:
    def __init__(self, fields):
        self.fields = fields
        self.seen = ""

    def propose_fields(self, text: str, task: str = "stop"):
        self.seen = text
        return {"fields": {"name": "晨光里社区", "address": "晨光路 18 号", "window_start": "08:00", "window_end": "09:30", "demand_kg": "110", "priority": "高", "contact": "值班台 [联系方式已移除]", "note": "东侧卸货口"}, "missing": [], "notes": ["需核对电梯"]}

    def test_connection(self):
        return None


def test_generate_draft_redacts_before_model_and_returns_proposals():
    fake = FakeModel({})
    result = generate_draft("晨光里 13800001001 08:00-09:30 110kg", fake, [{"name": "name", "label": "名称"}, {"name": "contact", "label": "联系人"}], "fake")
    assert "13800001001" not in fake.seen
    assert "[联系方式已移除]" in fake.seen
    assert result["fields"]["name"] == "晨光里社区"
    assert result["needs_review"] is True
    assert result["field_proposals"][0]["status"] == "待确认"
    assert "需核对电梯" in result["missing"][0] or "需核对电梯" in result["missing"][-1]


def test_generate_draft_rejects_empty_text():
    with pytest.raises(ModelError, match="请先"):
        generate_draft("   ", FakeModel({}), [])


def test_redact_helper():
    assert "13800001001" not in redact_contacts("13800001001")
    assert "a@b.com" not in redact_contacts("a@b.com")


def _response(status, payload):
    request = httpx.Request("POST", "https://example.com/chat/completions")
    return httpx.Response(status, json=payload, request=request)


def test_model_parses_openai_json_and_strips_fence(monkeypatch):
    payload = {"choices": [{"message": {"content": "```json\n{\"fields\":{\"name\":\"晨光里\"},\"missing\":[],\"notes\":[]}\n```"}}]}
    monkeypatch.setattr(httpx, "post", lambda *a, **k: _response(200, payload))
    client = OpenAICompatibleClient("https://example.com/v1", "m", "k")
    result = client.propose_fields("原文")
    assert result["fields"]["name"] == "晨光里"


def test_model_http_auth_and_protocol_errors(monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: _response(401, {}))
    with pytest.raises(ModelError, match="Key 无效"):
        OpenAICompatibleClient("https://example.com/v1", "m", "k").propose_fields("原文")
    monkeypatch.setattr(httpx, "post", lambda *a, **k: _response(200, {"choices": []}))
    with pytest.raises(ModelError, match="OpenAI 兼容"):
        OpenAICompatibleClient("https://example.com/v1", "m", "k").propose_fields("原文")


def test_model_rejects_non_json(monkeypatch):
    payload = {"choices": [{"message": {"content": "not json"}}]}
    monkeypatch.setattr(httpx, "post", lambda *a, **k: _response(200, payload))
    with pytest.raises(ModelError, match="合法 JSON"):
        OpenAICompatibleClient("https://example.com/v1", "m", "k").propose_fields("原文")


def test_model_test_connection(monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: _response(200, {"choices": [{"message": {"content": "ok"}}]}))
    OpenAICompatibleClient("https://example.com/v1", "m", "k").test_connection()
