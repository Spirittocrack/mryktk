# free signals: https://194-242-56-10.sslip.io/m/gh
"""AI 结构化输出 schema 约束（tech-spec §3.5）。

强制 JSON schema 校验：AI 只输出 {symbol, suggested_weight, rationale, references[], valid_until}。
Hard 边界：schema 中不含任何风控参数字段，AI 无法通过输出改仓位上限/亏损限制/杠杆/实盘开关。
"""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AISuggestionSchema(BaseModel):
    """AI 建议的受约束输出结构。extra=forbid 拒绝任何越权字段。"""

    model_config = ConfigDict(extra="forbid")

    symbol: str
    suggested_weight: Decimal = Field(ge=0, le=1)   # 仅 [0,1]，仅作建议权重
    rationale: str = ""
    references: list[str] = Field(default_factory=list)
    valid_until: str | None = None                   # ISO 时间字符串

    @field_validator("suggested_weight", mode="before")
    @classmethod
    def _coerce_weight(cls, v):
        return Decimal(str(v))


# 供 LLM 供应商结构化输出使用的 JSON Schema（tool/response_format 约束）
AI_SUGGESTION_JSON_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["symbol", "suggested_weight"],
    "properties": {
        "symbol": {"type": "string"},
        "suggested_weight": {"type": "number", "minimum": 0, "maximum": 1},
        "rationale": {"type": "string"},
        "references": {"type": "array", "items": {"type": "string"}},
        "valid_until": {"type": ["string", "null"]},
    },
}
