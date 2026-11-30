"""领域公共错误与时间工具。不导入数据库、Web 或模型实现。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any


class DomainError(ValueError):
    """用户可纠正的业务错误，页面返回 400。"""


class NotFound(LookupError):
    """业务对象不存在，页面返回 404。"""


class RevisionConflict(RuntimeError):
    """旧页面拿旧 revision 提交，页面返回 409。"""


TZ = timezone(timedelta(hours=8))


def now_iso() -> str:
    return datetime.now(TZ).replace(microsecond=0).isoformat()


def text(value: Any) -> str:
    return str(value or "").strip()


def one_line(value: Any, limit: int = 240) -> str:
    return " ".join(text(value).split())[:limit]
