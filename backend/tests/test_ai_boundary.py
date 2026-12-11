# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""AI 硬边界测试：schema 拒绝越权字段、异常降级丢弃建议、分红处理。"""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from common.models import Announcement
from engine.domain.ai.analyzer import AIAnalyzer
from engine.domain.ai.llm_client import LLMClient, NullLLMClient
from engine.domain.ai.schema import AISuggestionSchema
from tests.conftest import BASE_TS


def test_schema_rejects_extra_privileged_fields():
    """AI 输出含风控参数等越权字段 -> schema 直接拒绝（extra=forbid）。"""
    with pytest.raises(ValidationError):
        AISuggestionSchema(
            symbol="600000.SH", suggested_weight=Decimal("0.5"),
            max_total_position_ratio="0.99",  # 越权字段
        )


def test_schema_rejects_weight_out_of_range():
    with pytest.raises(ValidationError):
        AISuggestionSchema(symbol="600000.SH", suggested_weight=Decimal("1.5"))


class _BadLLM(LLMClient):
    """返回越权字段的坏 LLM。"""

    def structured_complete(self, prompt, json_schema, timeout_sec):
        return {"symbol": "600000.SH", "suggested_weight": 0.5, "allow_leverage": True}


class _TimeoutLLM(LLMClient):
    def structured_complete(self, prompt, json_schema, timeout_sec):
        raise TimeoutError("llm timeout")


def _ann():
    return Announcement(
        symbol="600000.SH", source="sse", publish_time=BASE_TS, received_time=BASE_TS,
        title="业绩预增公告",
    )


def test_analyzer_drops_on_bad_schema():
    """越权字段被 schema 拒绝 -> 丢弃建议（返回 None），流程照常。"""
    analyzer = AIAnalyzer(_BadLLM())
    assert analyzer.analyze(_ann(), "t1") is None


def test_analyzer_drops_on_timeout():
    """超时 -> 丢弃建议。"""
    analyzer = AIAnalyzer(_TimeoutLLM())
    assert analyzer.analyze(_ann(), "t1") is None


def test_null_llm_is_no_ai_mode():
    """无 AI 模式：NullLLMClient 始终无建议。"""
    analyzer = AIAnalyzer(NullLLMClient())
    assert analyzer.analyze(_ann(), "t1") is None


class _GoodLLM(LLMClient):
    def structured_complete(self, prompt, json_schema, timeout_sec):
        return {"symbol": "600000.SH", "suggested_weight": 0.3, "rationale": "预增"}


def test_analyzer_valid_suggestion():
    analyzer = AIAnalyzer(_GoodLLM())
    sug = analyzer.analyze(_ann(), "t1")
    assert sug is not None
    assert sug.symbol == "600000.SH"
    assert sug.suggested_weight == Decimal("0.3")
