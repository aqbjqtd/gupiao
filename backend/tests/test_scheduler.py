"""调度器单元测试：防抖冷却、并发跳过、刷新状态机（mock 数据获取层）。"""

import asyncio
from datetime import datetime
import time

import pandas as pd

from app.services import scheduler


def _run(coro):
    return asyncio.run(coro)


def _fresh_status():
    return {"is_running": False, "last_refresh": None, "message": ""}


def test_is_trading_day_uses_calendar(monkeypatch):
    """交易日历加载后按真实交易日判断（跳过节假日/周末）。"""
    monkeypatch.setattr(
        scheduler,
        "_trade_dates",
        {"2026-10-09", "2026-10-12"},  # 模拟：国庆调休后的交易日
    )
    assert scheduler.is_trading_day(datetime(2026, 10, 9, 9, 0)) is True
    assert scheduler.is_trading_day(datetime(2026, 10, 10, 9, 0)) is False  # 周六


def test_is_trading_day_fallback_weekday():
    """日历未加载时回退周一~周五判断。"""
    assert scheduler.is_trading_day(datetime(2026, 8, 28)) is True   # 周五
    assert scheduler.is_trading_day(datetime(2026, 8, 29)) is False  # 周六


def test_scheduled_refresh_skips_on_non_trading_day(monkeypatch):
    """定时刷新入口在非交易日直接跳过，不触发完整刷新。"""
    called = []

    async def fake_ensure():
        pass

    async def fake_full_refresh():
        called.append(1)

    monkeypatch.setattr(scheduler, "_ensure_trade_dates", fake_ensure)
    monkeypatch.setattr(scheduler, "run_full_refresh", fake_full_refresh)
    monkeypatch.setattr(scheduler, "is_trading_day", lambda d=None: False)

    _run(scheduler._scheduled_refresh())
    assert called == []


def test_scheduled_refresh_runs_on_trading_day(monkeypatch):
    """交易日则走完整刷新。"""
    called = []

    async def fake_ensure():
        pass

    async def fake_full_refresh():
        called.append(1)

    monkeypatch.setattr(scheduler, "_ensure_trade_dates", fake_ensure)
    monkeypatch.setattr(scheduler, "run_full_refresh", fake_full_refresh)
    monkeypatch.setattr(scheduler, "is_trading_day", lambda d=None: True)

    _run(scheduler._scheduled_refresh())
    assert called == [1]


def test_refresh_skipped_when_in_cooldown(monkeypatch):
    """距上次刷新 < 5 分钟时跳过，并给出冷却提示。"""
    status = _fresh_status()
    monkeypatch.setattr(scheduler, "_refresh_status", status)
    monkeypatch.setattr(scheduler, "_last_full_attempt", time.monotonic())  # 刚刚刷新过

    _run(scheduler.run_full_refresh())
    assert status["message"].startswith("冷却中")
    assert status["is_running"] is False


def test_refresh_skipped_when_already_running(monkeypatch):
    """is_running 时直接跳过（防重入）。"""
    status = {"is_running": True, "last_refresh": None, "message": "进行中"}
    monkeypatch.setattr(scheduler, "_refresh_status", status)
    monkeypatch.setattr(scheduler, "_last_full_attempt", 0.0)

    _run(scheduler.run_full_refresh())
    assert status["message"] == "进行中"  # 未被覆盖


def test_full_refresh_pipeline_success(monkeypatch):
    """完整链路：行情→财报→分红→筛选→保存，状态机走通。"""
    status = _fresh_status()
    monkeypatch.setattr(scheduler, "_refresh_status", status)
    monkeypatch.setattr(scheduler, "_last_full_attempt", 0.0)

    async def fake_spot(force=False):
        return pd.DataFrame({"code": ["600001"], "name": ["测试"]})

    async def fake_fin(force=False):
        return pd.DataFrame({"code": ["600001"]})

    async def fake_div(force=False):
        return pd.DataFrame({"code": ["600001"]})

    saved = []

    async def fake_save(df):
        saved.append(len(df))

    monkeypatch.setattr(scheduler, "fetch_spot_data", fake_spot)
    monkeypatch.setattr(scheduler, "fetch_financial_data", fake_fin)
    monkeypatch.setattr(scheduler, "fetch_dividend_data", fake_div)
    monkeypatch.setattr(
        scheduler, "run_screener",
        lambda s, f, d: pd.DataFrame({"code": ["600001"]}),
    )
    monkeypatch.setattr(scheduler, "save_results", fake_save)

    _run(scheduler.run_full_refresh())
    assert status["message"] == "刷新完成"
    assert status["last_refresh"] is not None
    assert status["is_running"] is False
    assert saved == [1]


def test_refresh_aborts_when_spot_fails(monkeypatch):
    """行情获取失败即中止，不继续财报/筛选。"""
    status = _fresh_status()
    monkeypatch.setattr(scheduler, "_refresh_status", status)
    monkeypatch.setattr(scheduler, "_last_full_attempt", 0.0)

    async def fake_spot(force=False):
        return None

    screener_called = []

    monkeypatch.setattr(scheduler, "fetch_spot_data", fake_spot)
    monkeypatch.setattr(scheduler, "fetch_financial_data", lambda force=False: _run_never())
    monkeypatch.setattr(
        scheduler, "run_screener",
        lambda s, f, d: screener_called.append(1) or pd.DataFrame(),
    )

    _run(scheduler.run_full_refresh())
    assert status["message"] == "获取行情失败"
    assert screener_called == []


async def _run_never():
    raise AssertionError("不应被调用")


def test_refresh_exception_sets_failure_message(monkeypatch):
    """异常时状态置为失败，且 is_running 复位。"""
    status = _fresh_status()
    monkeypatch.setattr(scheduler, "_refresh_status", status)
    monkeypatch.setattr(scheduler, "_last_full_attempt", 0.0)

    async def boom(force=False):
        raise RuntimeError("网络炸了")

    monkeypatch.setattr(scheduler, "fetch_spot_data", boom)

    _run(scheduler.run_full_refresh())
    assert "刷新失败" in status["message"]
    assert status["is_running"] is False
