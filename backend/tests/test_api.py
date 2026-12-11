"""API 层测试：统一响应结构、脱敏异常处理、七页端点可用。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.deps import get_app_state
from app.main import app
from common.enums import OrderSide
from common.models import (
    AccountSnapshot,
    Fill,
    OrderRequest,
    Position,
    RiskDecision,
    Signal,
    TradeIntent,
)
from tests.conftest import BASE_TS, make_security

client = TestClient(app)


def test_healthz():
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_overview_unified_response():
    r = client.get("/api/v1/overview")
    assert r.status_code == 200
    body = r.json()
    assert body["code"] == 0
    assert "net_asset" in body["data"]["metrics"]
    assert body["data"]["cash_policy"]["state"] in ("SELL_ONLY", "CHECK_PER_ORDER")
    # 醒目区分模拟/实盘
    assert body["data"]["status_bar"]["account_mode"] in ("SIM", "LIVE")


def test_all_seven_pages_endpoints():
    for path in [
        "/api/v1/overview",
        "/api/v1/positions",
        "/api/v1/orders",
        "/api/v1/ai-decisions",
        "/api/v1/risk",
        "/api/v1/settings",
    ]:
        assert client.get(path).status_code == 200
    # 回测发起
    assert (
        client.post(
            "/api/v1/backtest", json={"strategy": "trend_rs", "ai_mode": "NO_AI"}
        ).status_code
        == 200
    )


def test_backtest_result_survives_app_state_restart():
    response = client.post(
        "/api/v1/backtest", json={"strategy": "multi_factor", "ai_mode": "NO_AI"}
    )
    assert response.status_code == 200

    get_app_state.cache_clear()
    latest = client.get("/api/v1/backtest")

    assert latest.status_code == 200
    assert latest.json()["data"]["strategy_version"] == "1.1.0"


def test_overview_exposes_current_strategy_metadata():
    body = client.get("/api/v1/overview").json()["data"]["status_bar"]

    assert body["strategy"]["name"] == "multi_factor"
    assert body["strategy"]["display_name"] == "多因子突破策略"
    assert body["strategy"]["version"] == "1.1.0"
    assert body["strategy"]["rules"]


def test_orders_default_to_twenty_and_reconcile_legacy_status():
    state = get_app_state()
    prefix = "CO-PAGE-STATUS-"
    for index in range(21):
        client_order_id = f"{prefix}{index:02d}"
        state.order_repo.save_order(
            OrderRequest(
                account_id=state.account_id,
                client_order_id=client_order_id,
                trace_id=f"TRACE-PAGE-{index:02d}",
                symbol="600000.SH",
                side=OrderSide.BUY,
                price="10.0000",
                qty=100,
            ),
            "CREATED",
        )
    state.order_repo.save_trade(
        Fill(
            account_id=state.account_id,
            broker_order_id="BO-PAGE-STATUS-00",
            client_order_id=f"{prefix}00",
            broker_trade_id="BT-PAGE-STATUS-00",
            trade_date=BASE_TS.date(),
            symbol="600000.SH",
            side=OrderSide.BUY,
            price="10.0000",
            qty=100,
            ts=BASE_TS,
        )
    )
    state.order_repo.update_order_status(f"{prefix}00", "CREATED")

    first_page = client.get("/api/v1/orders").json()["data"]
    total = first_page["page_meta"]["total"]
    target_page = (total - 1) // 20 + 1
    last_page = client.get(f"/api/v1/orders?page={target_page}&size=20").json()["data"]
    matching = next(item for item in last_page["items"] if item["client_order_id"] == f"{prefix}00")

    assert first_page["page_meta"]["size"] == 20
    assert len(first_page["items"]) == 20
    assert total >= 21
    assert 1 <= len(last_page["items"]) <= 20
    assert matching["filled_qty"] == matching["qty"]
    assert matching["status"] == "FILLED"
    assert matching["filled_at"] == BASE_TS.isoformat()


def test_not_found_is_sanitized():
    r = client.get("/api/v1/orders/UNKNOWN/timeline")
    assert r.status_code == 404
    body = r.json()
    assert body["error"] == "not_found"
    # 不透传 stack / 内部路径
    assert "Traceback" not in body["message"]


def test_control_emergency_stop():
    r = client.post("/api/v1/control/emergency-stop", json={"reason": "test"})
    assert r.status_code == 200
    assert r.json()["data"]["result"]["new_orders_allowed"] is False
    # 恢复，避免影响其他用例
    client.post("/api/v1/control/resume", json={})


def test_settings_no_credentials_leaked():
    r = client.get("/api/v1/settings")
    body = r.json()
    # 数据源仅暴露 name/kind/priority/enabled，不含 token 等
    for s in body["data"]["datasources"]["sources"]:
        assert set(s.keys()) <= {"name", "kind", "priority", "enabled"}


def test_trading_tables_include_security_name():
    state = get_app_state()
    symbol = "600777.SH"
    state.market_repo.upsert_security(make_security(symbol=symbol, name="测试股份"))
    state.ledger_repo.save_position(
        state.account_id,
        Position(
            symbol=symbol,
            total_qty=100,
            sellable_qty=100,
            avg_cost="10.0000",
            market_price="11.0000",
        ),
    )
    state.order_repo.save_order(
        OrderRequest(
            account_id=state.account_id,
            client_order_id="CO-NAME-TEST",
            trace_id="TRACE-NAME-TEST",
            symbol=symbol,
            side=OrderSide.BUY,
            price="10.0000",
            qty=100,
        ),
        "ACKED",
    )
    state.audit_repo.save_decision(
        Signal(
            trace_id="TRACE-NAME-AI",
            symbol=symbol,
            side=OrderSide.BUY,
            reason="测试名称展示",
            strategy_version="test",
            ts=BASE_TS,
        )
    )

    assert (
        next(
            item
            for item in client.get("/api/v1/positions").json()["data"]["items"]
            if item["symbol"] == symbol
        )["name"]
        == "测试股份"
    )
    assert (
        next(
            item
            for item in client.get("/api/v1/orders").json()["data"]["items"]
            if item["symbol"] == symbol
        )["name"]
        == "测试股份"
    )
    assert (
        next(
            item
            for item in client.get("/api/v1/ai-decisions").json()["data"]["items"]
            if item["symbol"] == symbol
        )["name"]
        == "测试股份"
    )

    csv_text = client.get("/api/v1/orders/export").text
    assert "symbol,name,side" in csv_text
    assert "filled_at" in csv_text.splitlines()[0]
    assert "600777.SH,测试股份,BUY" in csv_text


def test_security_name_is_optional_for_legacy_rows():
    state = get_app_state()
    symbol = "600778.SH"
    state.market_repo.upsert_security(make_security(symbol=symbol, name=None))
    state.ledger_repo.save_position(
        state.account_id,
        Position(
            symbol=symbol,
            total_qty=100,
            sellable_qty=100,
            avg_cost="10.0000",
            market_price="10.0000",
        ),
    )

    item = next(
        item
        for item in client.get("/api/v1/positions").json()["data"]["items"]
        if item["symbol"] == symbol
    )
    assert item["name"] is None


def test_t0_and_t1_accounts_are_isolated_and_each_start_with_500k():
    t1 = client.get("/api/v1/overview").json()["data"]
    t0 = client.get("/api/v1/overview?account=T0").json()["data"]

    assert t1["status_bar"]["trading_cycle"] == "T1"
    assert t0["status_bar"]["trading_cycle"] == "T0"
    assert t1["status_bar"]["account_id"] != t0["status_bar"]["account_id"]
    t1_settings = client.get("/api/v1/settings").json()["data"]
    t0_settings = client.get("/api/v1/settings?account=T0").json()["data"]
    assert t1_settings["account"]["initial_cash"] == "500000.0000"
    assert t0_settings["account"]["initial_cash"] == "500000.0000"
    assert t0["metrics"]["net_asset"] == "500000.0000"


def test_orders_default_to_t1_and_t0_does_not_leak_t1_rows():
    state = get_app_state()
    state.order_repo.save_order(
        OrderRequest(
            account_id=state.account_id,
            client_order_id="CO-ACCOUNT-ISOLATION-T1",
            trace_id="TRACE-ACCOUNT-ISOLATION-T1",
            symbol="600000.SH",
            side=OrderSide.BUY,
            price="10.0000",
            qty=100,
        ),
        "ACKED",
    )

    assert any(
        item["client_order_id"] == "CO-ACCOUNT-ISOLATION-T1"
        for item in client.get("/api/v1/orders").json()["data"]["items"]
    )
    assert all(
        item["client_order_id"] != "CO-ACCOUNT-ISOLATION-T1"
        for item in client.get("/api/v1/orders?account=T0").json()["data"]["items"]
    )


def test_t0_settings_expose_supported_asset_types():
    data = client.get("/api/v1/settings?account=T0").json()["data"]
    assert data["account"]["initial_cash"] == "500000.0000"
    assert data["account"]["trading_cycle"] == "T0"
    backtest = client.post(
        "/api/v1/backtest?account=T0",
        json={"strategy": "trend_rs", "ai_mode": "NO_AI"},
    ).json()["data"]
    assert backtest["trading_cycle"] == "T0"
    persisted = client.get("/api/v1/backtest?account=T0").json()["data"]
    assert persisted["trading_cycle"] == "T0"
    assert client.get("/api/v1/backtest").json()["data"]["trading_cycle"] == "T1"
    assert "CONVERTIBLE_BOND" in data["account"]["eligible_security_types"]
    assert "BOND_ETF" in data["account"]["eligible_security_types"]


def test_order_timeline_is_rebuilt_from_persisted_records_after_restart():
    state = get_app_state()
    trace_id = "TRACE-PERSISTED-TIMELINE"
    client_order_id = "CO-PERSISTED-TIMELINE"
    state.audit_repo.save_decision(
        Signal(
            trace_id=trace_id,
            symbol="600000.SH",
            side=OrderSide.BUY,
            strength="0.8000",
            reason="持久化时间线测试",
            strategy_version="test-v1",
            data_version="quote-v1",
            ts=BASE_TS,
        ),
        state.account_id,
    )
    state.audit_repo.save_intent(
        TradeIntent(
            trace_id=trace_id,
            symbol="600000.SH",
            side=OrderSide.BUY,
            target_qty=100,
            ref_price="10.0000",
            signal_id=trace_id,
            ts=BASE_TS,
        ),
        state.account_id,
    )
    state.audit_repo.save_risk_record(
        RiskDecision(
            trace_id=trace_id,
            approved=True,
            adjusted_qty=100,
            checks=["total_position_limit:PASS"],
            asset_snapshot=AccountSnapshot(
                account_id=state.account_id,
                net_asset="100000.0000",
                available_cash="100000.0000",
                frozen_cash="0.0000",
                total_position_value="0.0000",
            ),
        ),
        state.account_id,
    )
    state.order_repo.save_order(
        OrderRequest(
            account_id=state.account_id,
            client_order_id=client_order_id,
            trace_id=trace_id,
            symbol="600000.SH",
            side=OrderSide.BUY,
            price="10.0000",
            qty=100,
        ),
        "ACKED",
    )
    state.order_repo.save_trade(
        Fill(
            account_id=state.account_id,
            broker_order_id="BO-PERSISTED-TIMELINE",
            client_order_id=client_order_id,
            broker_trade_id="BT-PERSISTED-TIMELINE",
            trade_date=BASE_TS.date(),
            symbol="600000.SH",
            side=OrderSide.BUY,
            price="10.0000",
            qty=100,
            fee="5.0000",
            ts=BASE_TS,
        )
    )

    get_app_state.cache_clear()
    timeline = client.get(f"/api/v1/orders/{client_order_id}/timeline").json()["data"]["timeline"]

    assert [item["stage"] for item in timeline] == [
        "SIGNAL_GENERATED",
        "INTENT_BUILT",
        "RISK_DECIDED",
        "ORDER_SUBMITTED",
        "TRADE_FILLED",
    ]
    assert all(item["ts"] for item in timeline)
    assert timeline[0]["detail"]["basis"] == "持久化时间线测试"
    assert timeline[-1]["detail"]["trade_id"] == "BT-PERSISTED-TIMELINE"


def test_overview_exposes_latest_account_reconciliation():
    state = get_app_state()
    state.reconciliation_repo.save_result(state.account_id, BASE_TS.date(), [{"type": "cash"}], 1)

    status_bar = client.get("/api/v1/overview").json()["data"]["status_bar"]

    assert status_bar["last_recon"] == BASE_TS.date().isoformat()
    assert status_bar["reconciliation"] == {
        "trade_date": BASE_TS.date().isoformat(),
        "unexplained_diff_count": 1,
        "status": "DIFF",
    }
