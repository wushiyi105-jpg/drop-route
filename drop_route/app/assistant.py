"""AI 字段草稿：把配送备注提取成站点表单候选，人工确认后才保存。

模型只拿脱敏后的业务文本，不接收完整手机号或邮箱；输出仍按字段白名单截断。
"""
from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field

from drop_route.domain.route import one_line
from drop_route.ports.model_client import ModelClient, ModelError

_CONTACT_RE = re.compile(
    r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}|(?<!\d)(?:\+?86[-\s]?)?1[3-9]\d{9}(?!\d)"
)


class Extraction(BaseModel):
    fields: dict[str, Any] = Field(default_factory=dict)
    missing: list[Any] = Field(default_factory=list)
    notes: list[Any] = Field(default_factory=list)


def redact_contacts(value: Any) -> str:
    return _CONTACT_RE.sub("[联系方式已移除]", str(value or ""))


def _missing_text(item: Any) -> str:
    if isinstance(item, dict):
        field = str(item.get("field") or "").strip()
        reason = str(item.get("reason") or "模型未提供").strip()
        return f"{field}：{reason}" if field else reason
    return str(item)


def generate_draft(text: str, client: ModelClient, product_fields: list[dict[str, Any]],
                   model_label: str = "") -> dict[str, Any]:
    if not text.strip():
        raise ModelError("empty_input", "请先粘贴或输入配送备注")
    safe_input = redact_contacts(text.strip())
    payload = client.propose_fields(safe_input, task="stop")
    extraction = Extraction.model_validate(payload)
    allowed = {str(field["name"]): field for field in product_fields}
    fields: dict[str, str] = {}
    proposals: list[dict[str, str]] = []
    missing: list[str] = []
    for name, spec in allowed.items():
        raw = extraction.fields.get(name)
        if raw is None or redact_contacts(raw).strip() == "":
            missing.append(f"{spec.get('label', name)}：模型未提供，待确认")
            continue
        value = redact_contacts(raw)[:2000]
        fields[name] = value
        proposals.append({
            "field": name,
            "label": str(spec.get("label", name)),
            "value": value,
            "status": "待确认",
            "source": model_label or "模型输出",
        })
    for item in extraction.missing:
        item_text = _missing_text(item)
        if item_text and item_text not in missing:
            missing.append(item_text)
    for note in extraction.notes:
        note_text = one_line(note, 240)
        if note_text and note_text not in missing:
            missing.append(f"说明：{note_text}")
    return {
        "fields": fields,
        "field_proposals": proposals,
        "missing": missing,
        "notes": [one_line(note, 240) for note in extraction.notes],
        "summary": f"识别 {len(fields)} 个字段；{len(proposals)} 个候选待核对，{len(missing)} 项缺失。",
        "ready": bool(fields),
        "needs_review": True,
        "model_label": model_label,
        "sent_text": safe_input,
    }


__all__ = ["Extraction", "generate_draft", "redact_contacts"]
