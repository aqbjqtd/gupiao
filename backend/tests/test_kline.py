"""K 线服务测试：内存缓存、MA 计算、新浪降级、缓存淘汰。"""

import asyncio

import pandas as pd
import pytest

from app.services import kline


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _clear_kline_cache():
    kline._kline_cache.clear()
    yield
    kline._kline_cache.clear()


def test_trim_cache_fifo_eviction():
    cache = {"a": 1, "b": 2, "c": 3}
    kline.trim_cache(cache, max_size=2)
    assert list(cache.keys()) == ["b", "c"]  # 最旧 a 被淘汰


def test_symbol_sina_shanghai_and_shenzhen():
    assert kline.symbol_sina("600001") == "sh600001"
    assert kline.symbol_sina("000001") == "sz000001"
    assert kline.symbol_sina("900901") == "sh900901"


def test_compute_ma_full_series():
    closes = [1.0, 2.0, 3.0, 4.0, 5.0]
    ma3 = kline.compute_ma(closes, 3)
    assert ma3[:2] == [None, None]
    assert ma3[2] == pytest.approx(2.0)
    assert ma3[4] == pytest.approx(4.0)


def test_compute_ma_short_series_returns_none():
    assert kline.compute_ma([1.0, 2.0], 5) == [None, None]


def test_parse_sina_kline_row_skips_old_dates():
    from datetime import datetime
    cutoff = datetime(2025, 1, 1)
    old = {"day": "2024-12-31", "open": "1", "high": "2", "low": "0.5",
           "close": "1.5", "volume": "100"}
    assert kline.parse_sina_kline_row(old, cutoff) is None
    new = {"day": "2025-06-01", "open": "1", "high": "2", "low": "0.5",
           "close": "1.5", "volume": "100"}
    row = kline.parse_sina_kline_row(new, cutoff)
    assert row["date"] == "2025-06-01"
    assert row["close"] == 1.5


def test_fetch_kline_em_success(monkeypatch):
    df = pd.DataFrame({
        "日期": [f"2025-01-{d:02d}" for d in range(1, 7)],
        "开盘": [10.0] * 6, "最高": [10.5] * 6, "最低": [9.8] * 6,
        "收盘": [10.0, 10.2, 10.1, 10.4, 10.3, 10.6], "成交量": [1000] * 6,
    })

    async def fake_run_akshare(func, *args, **kwargs):
        return df

    async def fake_rate_limit(endpoint="default"):
        pass

    monkeypatch.setattr(kline, "run_akshare", fake_run_akshare)
    monkeypatch.setattr(kline, "rate_limit", fake_rate_limit)

    result = _run(kline.fetch_kline_data("600001", months=12))
    assert result is not None and len(result) == 6
    assert result[4]["ma5"] is not None  # 第 5 根起有 MA5
    assert result[4]["ma5"] == 10.2  # (10.0+10.2+10.1+10.4+10.3)/5
    assert result[0]["ma5"] is None  # 不足窗口为 None


def test_fetch_kline_falls_back_to_sina(monkeypatch):
    async def fake_run_akshare(func, *args, **kwargs):
        raise RuntimeError("东财K线挂了")

    async def fake_rate_limit(endpoint="default"):
        pass

    async def fake_sina(code, months):
        return [{"date": "2025-01-02", "open": 1.0, "high": 1.1, "low": 0.9,
                 "close": 1.0, "volume": 1000, "ma5": None, "ma20": None, "ma60": None}]

    monkeypatch.setattr(kline, "run_akshare", fake_run_akshare)
    monkeypatch.setattr(kline, "rate_limit", fake_rate_limit)
    monkeypatch.setattr(kline, "_fetch_kline_sina", fake_sina)

    result = _run(kline.fetch_kline_data("600001", months=12))
    assert result is not None
    assert result[0]["date"] == "2025-01-02"


def test_fetch_kline_all_fail_returns_none(monkeypatch):
    async def fake_run_akshare(func, *args, **kwargs):
        raise RuntimeError("东财K线挂了")

    async def fake_rate_limit(endpoint="default"):
        pass

    async def fake_sina(code, months):
        raise RuntimeError("新浪K线挂了")

    monkeypatch.setattr(kline, "run_akshare", fake_run_akshare)
    monkeypatch.setattr(kline, "rate_limit", fake_rate_limit)
    monkeypatch.setattr(kline, "_fetch_kline_sina", fake_sina)

    result = _run(kline.fetch_kline_data("600001", months=12))
    assert result is None


def test_fetch_kline_cache_hit(monkeypatch):
    """第二次请求命中内存缓存，不再发起网络调用。"""
    fetched = []

    async def fake_run_akshare(func, *args, **kwargs):
        fetched.append(1)
        return pd.DataFrame({
            "日期": ["2025-01-02"], "开盘": [10.0], "最高": [10.5],
            "最低": [9.8], "收盘": [10.2], "成交量": [900],
        })

    async def fake_rate_limit(endpoint="default"):
        pass

    monkeypatch.setattr(kline, "run_akshare", fake_run_akshare)
    monkeypatch.setattr(kline, "rate_limit", fake_rate_limit)

    first = _run(kline.fetch_kline_data("600001", months=6))
    second = _run(kline.fetch_kline_data("600001", months=6))
    assert first is not None and second is not None
    assert len(fetched) == 1  # 第二次走缓存
