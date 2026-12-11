# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""自选股与个股行情路由（tech-spec §4 扩展）。

采纳 AgentKnow doc_3930：router 只做协议处理（参数校验、调用 service、响应转换），
业务逻辑在 `WatchlistService`；每个接口专属 Req/Resp 模型，不复用。

只读边界：这些接口只查行情与指标，不产生任何委托（唯一下单主体为 engine）。
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Query

from app.deps import AccountView, get_account_state
from app.schemas.responses import (
    KlineBar,
    ResponseModel,
    SearchHitItem,
    SecurityDetailResp,
    SecuritySearchResp,
    WatchlistAddReq,
    WatchlistAddResp,
    WatchlistQuoteItem,
    WatchlistRemoveResp,
    WatchlistResp,
)
from common.errors import NotFoundError

router = APIRouter()

# 前端可选周期（与 service.SUPPORTED_FREQS 对齐，用 Literal 让 FastAPI 做枚举校验）
FreqLiteral = Literal["5m", "15m", "30m", "60m", "1d", "1w", "1M"]


def _s(value: Decimal | None) -> str | None:
    """Decimal -> 字符串（金额/指标一律字符串传输保精度）。"""
    return str(value) if value is not None else None


def _stringify_indicators(raw: dict[str, object]) -> dict[str, object]:
    """指标快照中的 Decimal 递归转字符串，保持 JSON 精度。"""
    out: dict[str, object] = {}
    for key, value in raw.items():
        if isinstance(value, Decimal):
            out[key] = str(value)
        elif isinstance(value, dict):
            out[key] = {k: _s(v) if isinstance(v, Decimal) else v for k, v in value.items()}
        else:
            out[key] = value
    return out


@router.get("/securities/search", response_model=ResponseModel[SecuritySearchResp])
def search_securities(
    q: str = Query(..., min_length=1, max_length=32, description="代码/名称/拼音"),
    limit: int = Query(10, ge=1, le=50),
    state: AccountView = Depends(get_account_state),
) -> ResponseModel[SecuritySearchResp]:
    """搜索 A 股，用于自选股添加时的联想输入。"""
    hits = state.watchlist.search(q, limit=limit)
    return ResponseModel(
        data=SecuritySearchResp(
            items=[
                SearchHitItem(
                    symbol=h.symbol,
                    name=h.name,
                    market_label=h.market_label,
                    security_type=h.security_type.value,
                    trading_cycle=h.trading_cycle.value,
                )
                for h in hits
            ]
        )
    )


@router.get("/watchlist", response_model=ResponseModel[WatchlistResp])
def list_watchlist(
    state: AccountView = Depends(get_account_state),
) -> ResponseModel[WatchlistResp]:
    """自选股列表（含实时行情与涨跌幅）。取不到行情的标的标 stale。"""
    state.watchlist.ensure_defaults()
    items = [
        WatchlistQuoteItem(
            symbol=w.symbol,
            name=w.name,
            note=w.note,
            price=_s(w.price),
            prev_close=_s(w.prev_close),
            change=_s(w.change),
            change_pct=_s(w.change_pct),
            volume=_s(w.volume),
            stale=w.stale,
            security_type=w.security_type.value,
            trading_cycle=w.trading_cycle.value,
            quantity_unit=w.quantity_unit,
        )
        for w in state.watchlist.list_with_quotes()
    ]
    return ResponseModel(data=WatchlistResp(items=items))


@router.post("/watchlist", response_model=ResponseModel[WatchlistAddResp])
def add_watchlist(
    req: WatchlistAddReq,
    state: AccountView = Depends(get_account_state),
) -> ResponseModel[WatchlistAddResp]:
    """添加自选股。重复添加幂等（added=False），不报错。"""
    added = state.watchlist.add(req.symbol, name=req.name, note=req.note)
    return ResponseModel(data=WatchlistAddResp(symbol=req.symbol, added=added))


@router.delete("/watchlist/{symbol}", response_model=ResponseModel[WatchlistRemoveResp])
def remove_watchlist(
    symbol: str,
    state: AccountView = Depends(get_account_state),
) -> ResponseModel[WatchlistRemoveResp]:
    """移除自选股。"""
    removed = state.watchlist.remove(symbol)
    return ResponseModel(data=WatchlistRemoveResp(symbol=symbol, removed=removed))


@router.get("/securities/{symbol}/detail", response_model=ResponseModel[SecurityDetailResp])
def security_detail(
    symbol: str,
    freq: FreqLiteral = Query("1d", description="K 线周期"),
    bars: int = Query(120, ge=20, le=500, description="回看根数"),
    state: AccountView = Depends(get_account_state),
) -> ResponseModel[SecurityDetailResp]:
    """个股详情：实时行情 + K 线 + 全套技术指标 + 多因子评分。"""
    detail = state.watchlist.detail(symbol, freq=freq, bars=bars)
    if detail.quote is None and not detail.klines:
        # 行情与历史都取不到：代码不存在或数据源全部不可用
        raise NotFoundError(f"未找到标的 {symbol} 的行情数据")

    quote = detail.quote
    change_pct = None
    if quote is not None and quote.prev_close and quote.prev_close > 0:
        change_pct = (
            (quote.price - quote.prev_close) / quote.prev_close * Decimal("100")
        ).quantize(Decimal("0.01"))

    return ResponseModel(
        data=SecurityDetailResp(
            symbol=detail.symbol,
            name=detail.name,
            freq=detail.freq,
            price=_s(quote.price) if quote else None,
            prev_close=_s(quote.prev_close) if quote else None,
            change_pct=_s(change_pct),
            stale=quote is None or quote.stale,
            bars=[
                KlineBar(
                    ts=k.ts.isoformat(),
                    open=str(k.open),
                    high=str(k.high),
                    low=str(k.low),
                    close=str(k.close),
                    volume=str(k.volume),
                )
                for k in detail.klines
            ],
            indicators=_stringify_indicators(detail.indicators),
            conviction=_s(detail.conviction),
            conviction_reason=detail.conviction_reason,
            security_type=detail.security_type.value,
            trading_cycle=detail.trading_cycle.value,
            quantity_unit=detail.quantity_unit,
        )
    )
