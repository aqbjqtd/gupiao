"""调度器单元测试：防抖冷却、并发跳过、刷新状态机（mock 数据获取层）。"""

import asyncio
import time

import pandas as pd

from app.services import scheduler


def _run(coro):
    return asyncio.run(coro)


def _fresh_status():
    return {"is_running": False, "last_refresh": None, "message": ""}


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
