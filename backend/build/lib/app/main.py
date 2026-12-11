# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""FastAPI ASGI 入口（tech-spec §4）。

- 挂载 /api/v1/* 各资源路由（子路由必须显式 include）
- CORS
- 统一异常处理器：业务错误返回稳定错误码，未知异常脱敏为 internal_error（doc_3476）
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.routers import (
    ai_decisions,
    backtest,
    control,
    orders,
    overview,
    positions,
    risk,
    settings,
)
from common.errors import DomainError, ErrorCode, NotFoundError
from pkg.config import app_config
from pkg.logging import get_logger, setup_logging

setup_logging()
log = get_logger(__name__)

_cfg = app_config().get("app", {})
_PREFIX = _cfg.get("api_prefix", "/api/v1")

app = FastAPI(title="A 股 AI 量化交易系统 API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cfg.get("cors_origins", ["http://localhost:5173"]),
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------- 统一异常处理器（脱敏，稳定错误码） ----------

@app.exception_handler(DomainError)
async def domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:
    """业务异常 -> 稳定错误码 + 安全 message；不透传 stack/SQL/内部路径。"""
    status = 404 if isinstance(exc, NotFoundError) else 400
    return JSONResponse(
        status_code=status,
        content={"code": 1, "error": exc.code, "message": exc.message, "data": None},
    )


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={"code": 1, "error": ErrorCode.VALIDATION, "message": "请求参数校验失败", "data": None},
    )


@app.exception_handler(Exception)
async def unhandled_handler(request: Request, exc: Exception) -> JSONResponse:
    """未知异常脱敏兜底：仅日志记录详情，客户端只见 internal_error。"""
    log.exception("unhandled error path=%s", request.url.path)
    return JSONResponse(
        status_code=500,
        content={"code": 1, "error": ErrorCode.INTERNAL, "message": "服务器内部错误", "data": None},
    )


# ---------- 路由挂载（显式 include） ----------

for module in (overview, positions, orders, ai_decisions, risk, control, backtest, settings):
    app.include_router(module.router, prefix=_PREFIX, tags=[module.__name__.split(".")[-1]])


@app.get("/healthz")
def healthz() -> dict:
    """健康检查。"""
    return {"status": "ok"}
