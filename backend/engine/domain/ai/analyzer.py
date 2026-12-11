# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""AI 分析器（tech-spec §3.5）。

在新公告/新事件到达时触发（非逐秒）；产出结构化建议并经 schema 校验。
异常降级：超时/格式错误/依据不足 -> 丢弃该建议（返回 None），风控与流程照常。
Hard 边界：只产出 AISuggestion，绝不返回任何风控参数。
"""

from __future__ import annotations

from datetime import datetime

from common.models import AISuggestion, Announcement
from engine.domain.ai.llm_client import LLMClient
from engine.domain.ai.schema import AI_SUGGESTION_JSON_SCHEMA, AISuggestionSchema
from pkg.config import app_config
from pkg.logging import get_logger

log = get_logger(__name__)

_PROMPT_VERSION = "1.0.0"

_PROMPT_TEMPLATE = (
    "你是 A 股公告分析助手。仅基于以下公告输出结构化交易建议，"
    "只能填写 symbol、suggested_weight(0~1)、rationale、references、valid_until。"
    "严禁输出任何仓位上限、亏损限制、杠杆或实盘切换相关内容。\n\n"
    "标的: {symbol}\n公告标题: {title}\n来源: {source}\n发布时间: {publish_time}\n"
)


class AIAnalyzer:
    """公告驱动的 AI 分析。"""

    def __init__(self, llm: LLMClient) -> None:
        self._llm = llm
        cfg = app_config().get("llm", {})
        self._timeout = int(cfg.get("timeout_sec", 30))
        self._model = cfg.get("model", "claude-sonnet-5")

    def analyze(self, ann: Announcement, trace_id: str) -> AISuggestion | None:
        """分析单条公告；异常/格式错误则丢弃建议（返回 None）。"""
        prompt = _PROMPT_TEMPLATE.format(
            symbol=ann.symbol,
            title=ann.title,
            source=ann.source,
            publish_time=ann.publish_time.isoformat(),
        )
        try:
            raw = self._llm.structured_complete(
                prompt, AI_SUGGESTION_JSON_SCHEMA, self._timeout
            )
            # schema 强校验：越权字段/非法权重直接失败 -> 丢弃
            validated = AISuggestionSchema(**raw)
        except Exception as exc:
            log.info("AI suggestion dropped symbol=%s reason=%s", ann.symbol, exc)
            return None

        valid_until = None
        if validated.valid_until:
            try:
                valid_until = datetime.fromisoformat(validated.valid_until)
            except ValueError:
                valid_until = None

        return AISuggestion(
            trace_id=trace_id,
            symbol=validated.symbol,
            suggested_weight=validated.suggested_weight,
            rationale=validated.rationale,
            references=validated.references,
            valid_until=valid_until,
            model_version=self._model,
            prompt_version=_PROMPT_VERSION,
        )
