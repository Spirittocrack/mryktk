# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""统一错误码与业务异常。

采纳 AgentKnow 规范（doc_3476）：业务错误经统一异常处理器返回脱敏标准结构，
错误响应带稳定错误码，不透传 stack / SQL / 内部路径。
"""

from __future__ import annotations


class ErrorCode:
    """稳定错误码集合，供 api 统一响应与调用方区分。"""

    INTERNAL = "internal_error"
    NOT_FOUND = "not_found"
    VALIDATION = "validation_error"
    RISK_REJECTED = "risk_rejected"
    MARKET_STALE = "market_stale"
    DUPLICATE = "duplicate"
    GATEWAY_ERROR = "gateway_error"
    STATE_CONFLICT = "state_conflict"
    SINGLE_INSTANCE = "single_instance_violation"


class DomainError(Exception):
    """领域层业务异常基类；携带稳定错误码与可安全外露的 message。"""

    code: str = ErrorCode.INTERNAL

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code


class NotFoundError(DomainError):
    code = ErrorCode.NOT_FOUND


class ValidationError(DomainError):
    code = ErrorCode.VALIDATION


class RiskRejectedError(DomainError):
    """风控拒绝：越权 / 超限委托被拦截。"""

    code = ErrorCode.RISK_REJECTED


class MarketStaleError(DomainError):
    """行情过期/缺失/异常，拒绝依赖该行情的新订单。"""

    code = ErrorCode.MARKET_STALE


class DuplicateError(DomainError):
    """重复回报/重复下单去重命中。"""

    code = ErrorCode.DUPLICATE


class GatewayError(DomainError):
    """交易网关/券商适配器异常。"""

    code = ErrorCode.GATEWAY_ERROR


class StateConflictError(DomainError):
    """状态机/闸门不允许当前操作（如未放行下单）。"""

    code = ErrorCode.STATE_CONFLICT


class SingleInstanceError(DomainError):
    """同一账户已有有效下单实例，拒绝二次启动。"""

    code = ErrorCode.SINGLE_INSTANCE
