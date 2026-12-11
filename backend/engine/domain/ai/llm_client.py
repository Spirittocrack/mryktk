# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""LLM 客户端抽象（tech-spec §1.2 / §3.5）。

统一 LLMClient 抽象，默认 Claude 系列（claude-opus-5 / claude-sonnet-5，供应商可配置）。
- 结构化输出（JSON schema 约束）
- 超时/降级隔离：超时或格式错误 -> 抛异常，由 analyzer 丢弃建议
- API Key 仅经环境变量读取，禁止硬编码
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from pkg.config import app_config, llm_api_key
from pkg.logging import get_logger

log = get_logger(__name__)


class LLMClient(ABC):
    """LLM 客户端接口。生产实现调用 Anthropic Messages API 并强制结构化输出。"""

    @abstractmethod
    def structured_complete(
        self, prompt: str, json_schema: dict[str, Any], timeout_sec: int
    ) -> dict[str, Any]:
        """返回符合 json_schema 的结构化 dict；超时/失败抛异常。"""


class NullLLMClient(LLMClient):
    """空实现：用于"无 AI"对照版本与无 API Key 时的降级。始终无建议。"""

    def structured_complete(
        self, prompt: str, json_schema: dict[str, Any], timeout_sec: int
    ) -> dict[str, Any]:
        raise RuntimeError("LLM 未启用（NullLLMClient）")


class AnthropicLLMClient(LLMClient):
    """Anthropic Claude 客户端。

    默认模型取 conf/config.yaml -> llm.model（claude-sonnet-5，低频决策控成本；
    重要分析可切 claude-opus-5）。API Key 仅经环境变量读取。
    """

    def __init__(self, model: str | None = None) -> None:
        cfg = app_config().get("llm", {})
        self.model = model or cfg.get("model", "claude-sonnet-5")
        self._api_key = llm_api_key()

    def structured_complete(
        self, prompt: str, json_schema: dict[str, Any], timeout_sec: int
    ) -> dict[str, Any]:
        if not self._api_key:
            raise RuntimeError("缺少 ANTHROPIC_API_KEY，LLM 不可用")
        # 说明：为避免在无网络/无 SDK 环境构建失败，这里延迟导入 anthropic。
        # 生产环境安装 anthropic 后走真实结构化输出（tool_use 强制 schema）。
        try:
            import anthropic  # type: ignore
        except ImportError as exc:
            raise RuntimeError("未安装 anthropic SDK") from exc

        client = anthropic.Anthropic(api_key=self._api_key, timeout=timeout_sec)
        resp = client.messages.create(
            model=self.model,
            max_tokens=1024,
            tools=[
                {
                    "name": "emit_suggestion",
                    "description": "输出结构化交易建议（仅分析材料，无权修改风控）",
                    "input_schema": json_schema,
                }
            ],
            tool_choice={"type": "tool", "name": "emit_suggestion"},
            messages=[{"role": "user", "content": prompt}],
        )
        for block in resp.content:
            if getattr(block, "type", None) == "tool_use":
                return dict(block.input)
        raise RuntimeError("LLM 未返回结构化工具调用")


def build_llm_client() -> LLMClient:
    """按配置与环境构建 LLM 客户端；无 Key 时降级为 NullLLMClient。"""
    if llm_api_key():
        return AnthropicLLMClient()
    log.info("no LLM api key configured, falling back to NullLLMClient (no-AI mode)")
    return NullLLMClient()
