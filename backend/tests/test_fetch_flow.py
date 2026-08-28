"""三源降级主流程测试（mock 网络层与缓存层，不发真实请求）。

核心断言：fetch_spot_data 的降级链
  东财成功 → 不用降级
  东财失败 → 新浪
  东财+新浪失败 → 腾讯
  三路全失败 → 过期缓存兜底 → None
"""

import asyncio

import pandas as pd

from app.services import data_fetcher


def _run(coro):
    return asyncio.run(coro)


def _spot_df(source: str) -> pd.DataFrame:
    """构造不同源的行情 DataFrame（模拟各自字段完整度）。"""
    return pd.DataFrame({
        "code": ["600001", "000002"],
        "name": ["测试A", "测试B"],
        "price": [10.0, 5.0],
        "change_pct": [1.0, -1.0],
        "pe": [10.0, 20.0],
        "pb": [1.0, 2.0],
        "market_cap": [100.0, 200.0],
        "turnover_rate": [2.0, 3.0],
        "industry": ["电子", "医药"] if source == "em" else [None, None],
        "high_60d": [5.0, -3.0] if source != "sina" else [None, None],
    })


def _patch_sources(monkeypatch, em=None, sina=None, tencent=None):
    """mock 三个行情源；值为 None 表示该源抛异常。"""
    async def _wrap(fn, name):
        if fn is None:
            raise RuntimeError(f"{name} 源挂了")
        return fn()

    async def fake_em():
        return await _wrap(em, "em")

    async def fake_sina():
        return await _wrap(sina, "sina")

    async def fake_tencent():
        return await _wrap(tencent, "tencent")

    monkeypatch.setattr(data_fetcher, "_fetch_spot_em", fake_em)
    monkeypatch.setattr(data_fetcher, "_fetch_spot_sina", fake_sina)
    monkeypatch.setattr(data_fetcher, "_fetch_spot_tencent", fake_tencent)


def _patch_cache(monkeypatch, cached=None, stale=None, force=True):
    """mock 缓存层；force=True 时跳过有效缓存检查。"""
    calls = {"set": 0}

    async def fake_get(cache_type):
        return cached

    async def fake_set(cache_type, data, ttl):
        calls["set"] += 1

    async def fake_stale(cache_type):
        return stale

    monkeypatch.setattr(data_fetcher, "get_cache", fake_get)
    monkeypatch.setattr(data_fetcher, "set_cache", fake_set)
    monkeypatch.setattr(data_fetcher, "get_cache_stale", fake_stale)
    return calls


def test_em_success_no_fallback(monkeypatch):
    """主源成功：只用东财，不降级。"""
    _patch_sources(monkeypatch, em=lambda: _spot_df("em"))
    _patch_cache(monkeypatch, force=True)

    result = _run(data_fetcher.fetch_spot_data(force=True))
    assert result is not None and len(result) == 2
    assert result["industry"].iloc[0] == "电子"  # 东财字段完整


def test_em_failure_falls_back_to_sina(monkeypatch):
    """东财失败 → 新浪。"""
    _patch_sources(monkeypatch, em=None, sina=lambda: _spot_df("sina"))
    _patch_cache(monkeypatch, force=True)

    result = _run(data_fetcher.fetch_spot_data(force=True))
    assert result is not None and len(result) == 2
    assert result["industry"].iloc[0] is None  # 新浪缺行业
    assert result["high_60d"].iloc[0] is None


def test_em_sina_failure_falls_back_to_tencent(monkeypatch):
    """东财+新浪失败 → 腾讯（含 60 日涨跌幅）。"""
    _patch_sources(monkeypatch, em=None, sina=None, tencent=lambda: _spot_df("tencent"))
    _patch_cache(monkeypatch, force=True)

    result = _run(data_fetcher.fetch_spot_data(force=True))
    assert result is not None and len(result) == 2
    assert result["high_60d"].iloc[0] == 5.0  # 腾讯含 zdf_d60
    assert result["industry"].iloc[0] is None


def test_all_sources_fail_uses_stale_cache(monkeypatch):
    """三路全失败 → 过期缓存兜底。"""
    _patch_sources(monkeypatch, em=None, sina=None, tencent=None)
    stale = [{"code": "600001", "name": "兜底", "price": 9.0}]
    _patch_cache(monkeypatch, force=True, stale=stale)

    result = _run(data_fetcher.fetch_spot_data(force=True))
    assert result is not None
    assert result.iloc[0]["name"] == "兜底"


def test_all_sources_fail_no_cache_returns_none(monkeypatch):
    """三路全失败且无兜底缓存 → None。"""
    _patch_sources(monkeypatch, em=None, sina=None, tencent=None)
    _patch_cache(monkeypatch, force=True, stale=None)

    result = _run(data_fetcher.fetch_spot_data(force=True))
    assert result is None


def test_valid_cache_skips_fetch(monkeypatch):
    """有效缓存命中：不触发任何网络源（force=False）。

    注：fetch_spot_data 要求缓存条数 > 100 才视为有效（防空缓存误判），
    因此这里构造 101 条缓存记录。
    """
    fetched = []
    _patch_sources(monkeypatch, em=lambda: fetched.append("em") or _spot_df("em"))
    cached = [{"code": "600001", "name": "缓存", "price": 8.0} for _ in range(101)]
    _patch_cache(monkeypatch, cached=cached, force=False)

    result = _run(data_fetcher.fetch_spot_data(force=False))
    assert fetched == []  # 没有网络调用
    assert result.iloc[0]["name"] == "缓存"
    assert len(result) == 101


def test_force_true_bypasses_valid_cache(monkeypatch):
    """force=True 时跳过有效缓存，直接重新抓取。"""
    _patch_sources(monkeypatch, em=lambda: _spot_df("em"))
    calls = _patch_cache(monkeypatch, cached=[{"code": "OLD"}], force=True)

    result = _run(data_fetcher.fetch_spot_data(force=True))
    assert result is not None
    assert result["code"].iloc[0] == "600001"  # 新抓取的，非缓存 OLD
    assert calls["set"] == 1  # 抓取后写缓存
