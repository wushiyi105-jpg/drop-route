"""模型端口：应用层只依赖这个协议，不直接碰 HTTP。"""
from __future__ import annotations

from typing import Any, Protocol


class ModelError(Exception):
    """模型不可用、超时或输出不符合约定。code 供页面稳定展示。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ModelClient(Protocol):
    def propose_fields(self, text: str, task: str = "stop") -> dict[str, Any]:
        """从自由文本提取字段，返回 {"fields": {...}, "missing": [...], "notes": [...]}。"""

    def plan_trace(self, context: dict[str, Any], history: list[dict[str, Any]]) -> dict[str, Any]:
        """读取工具轨迹后选择下一步业务工具或结束。"""

    def judge_trace(self, context: dict[str, Any], history: list[dict[str, Any]]) -> dict[str, Any]:
        """输出风险等级、类型、理由、来源和待核实。"""

    def explain_trace(
        self,
        context: dict[str, Any],
        history: list[dict[str, Any]],
        judgment: dict[str, Any],
    ) -> dict[str, Any]:
        """用业务语言解释判断，并给出可定位来源。"""

    def generate_memo(
        self,
        context: dict[str, Any],
        history: list[dict[str, Any]],
        judgment: dict[str, Any],
        explanation: dict[str, Any],
    ) -> dict[str, Any]:
        """生成可编辑、可保存、可导出的路线处置备忘录。"""

    def test_connection(self) -> None:
        """发一次最小请求；失败抛 ModelError。"""


__all__ = ["ModelClient", "ModelError"]
