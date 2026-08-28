"""路由层行为测试（TestClient + 临时测试库，不发起真实网络请求）。"""

import asyncio

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.database import async_session, ScreenResult
from app.main import app
from app.routers import stocks as stocks_router


def _run(coro):
    return asyncio.run(coro)


def _insert_stock(code="600001", name="测试股", **kw):
    async def _insert():
        async with async_session() as session:
            session.add(ScreenResult(code=code, name=name, rank=1, total_score=88.0, **kw))
            await session.commit()
    _run(_insert())


def test_health_ok():
    client = TestClient(app)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert "time" in body
    assert "last_refresh" in body
    assert "data_stale" in body


def test_health_empty_db_reports_stale_data():
    """无筛选结果时健康检查应标记数据过期（而非假装健康）。"""
    client = TestClient(app)
    resp = client.get("/api/health")
    body = resp.json()
    assert body["last_refresh"] is None
    assert body["data_stale"] is True


def test_get_stocks_returns_db_rows():
    _insert_stock()
    client = TestClient(app)
    resp = client.get("/api/stocks")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) >= 1
    assert data[0]["code"] == "600001"
    assert data[0]["total_score"] == 88.0


def test_get_stocks_empty_returns_empty_list():
    client = TestClient(app)
    resp = client.get("/api/stocks")
    assert resp.status_code == 200
    assert resp.json() == []


def test_get_stock_detail_ok():
    _insert_stock(code="600001", name="测试股", industry="电子")
    client = TestClient(app)
    resp = client.get("/api/stocks/600001")
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == "600001"
    assert body["name"] == "测试股"
    assert body["industry"] == "电子"
    assert body["financials"] == []  # 财务历史由 /financial 单独请求


def test_get_stock_detail_not_found():
    client = TestClient(app)
    resp = client.get("/api/stocks/999999")
    assert resp.status_code == 404
    assert "不存在" in resp.json()["detail"]


def test_get_kline_ok(monkeypatch):
    _insert_stock(code="600001", name="测试股")

    async def fake_kline(code, months=12):
        return [{"date": "2025-01-01", "open": 1.0, "high": 1.1, "low": 0.9,
                 "close": 1.0, "volume": 1000, "ma5": 1.0, "ma20": 1.0, "ma60": 1.0}]

    monkeypatch.setattr(stocks_router, "fetch_kline_data", fake_kline)
    client = TestClient(app)
    resp = client.get("/api/stocks/600001/kline?months=12")
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == "600001"
    assert body["adj_type"] == "前复权"
    assert len(body["data"]) == 1


def test_get_kline_timeout_returns_504(monkeypatch):
    _insert_stock(code="600001", name="测试股")

    async def slow_kline(code, months=12):
        await asyncio.sleep(30)
        return []

    monkeypatch.setattr(stocks_router, "fetch_kline_data", slow_kline)
    monkeypatch.setattr(stocks_router, "_KLINE_FETCH_TIMEOUT", 0.05)
    client = TestClient(app)
    resp = client.get("/api/stocks/600001/kline")
    assert resp.status_code == 504
    assert "超时" in resp.json()["detail"]


def test_get_kline_failure_returns_500(monkeypatch):
    _insert_stock(code="600001", name="测试股")

    async def broken_kline(code, months=12):
        return None

    monkeypatch.setattr(stocks_router, "fetch_kline_data", broken_kline)
    client = TestClient(app)
    resp = client.get("/api/stocks/600001/kline")
    assert resp.status_code == 500


def test_get_kline_unknown_stock_returns_404():
    client = TestClient(app)
    resp = client.get("/api/stocks/888888/kline")
    assert resp.status_code == 404


def test_refresh_status_shape():
    client = TestClient(app)
    resp = client.get("/api/refresh/status")
    assert resp.status_code == 200
    body = resp.json()
    assert "is_running" in body
    assert "last_refresh" in body
    assert "message" in body


def test_trigger_refresh_starts_task(monkeypatch):
    started = []

    async def fake_refresh():
        started.append(1)

    monkeypatch.setattr(stocks_router, "run_full_refresh", fake_refresh)
    client = TestClient(app)
    resp = client.post("/api/refresh")
    assert resp.status_code == 200
    body = resp.json()
    assert body["message"] == "刷新任务已启动"
    assert "status" in body
    # 给后台任务一个事件循环机会
    _run(asyncio.sleep(0.05))
    assert started == [1]


def test_financial_history_timeout_returns_empty(monkeypatch):
    """冷缓存时财报抓取很慢，详情页必须快速降级为空数组而不是卡死。"""
    async def slow_fetch():
        await asyncio.sleep(30)
        return pd.DataFrame()

    monkeypatch.setattr(stocks_router, "fetch_financial_data", slow_fetch)
    monkeypatch.setattr(stocks_router, "_FINANCIAL_FETCH_TIMEOUT", 0.05)

    result = _run(stocks_router._get_financial_history("600001"))
    assert result == []


def test_financial_history_fast_path_uses_cache(monkeypatch):
    """快路径：缓存命中时按 code 过滤原始记录，不触发全市场抓取。"""
    cached = [
        {"code": "600001", "year": 2024, "roe": 12.0, "gross_margin": 38.0,
         "revenue_growth": 8.0, "profit_growth": 9.0,
         "revenue": 9e8, "profit": float("nan")},
        {"code": "600001", "year": 2025, "roe": 15.0, "gross_margin": 40.0,
         "revenue_growth": 10.0, "profit_growth": 12.0,
         "revenue": 1e9, "profit": 1.2e8},
        {"code": "600002", "year": 2025, "roe": 99.0, "gross_margin": 99.0,
         "revenue_growth": 99.0, "profit_growth": 99.0,
         "revenue": 1.0, "profit": 1.0},
    ]

    async def fake_get_cache(cache_type):
        return cached

    async def unexpected_fetch():
        raise AssertionError("缓存命中时不应触发全市场抓取")

    monkeypatch.setattr(stocks_router, "get_cache", fake_get_cache)
    monkeypatch.setattr(stocks_router, "fetch_financial_data", unexpected_fetch)

    result = _run(stocks_router._get_financial_history("600001"))
    assert len(result) == 2  # 只取目标股票，最多 4 期
    assert result[0]["quarter"] == "2025年报"  # 最新在前
    assert result[1]["quarter"] == "2024年报"
    assert result[1]["profit"] is None  # NaN → None


def test_financial_history_fetch_error_returns_empty(monkeypatch):
    async def broken_fetch():
        raise RuntimeError("akshare 挂了")

    monkeypatch.setattr(stocks_router, "fetch_financial_data", broken_fetch)

    result = _run(stocks_router._get_financial_history("600001"))
    assert result == []


def test_financial_history_latest_first_and_sanitizes_nan(monkeypatch):
    async def fake_fetch():
        return pd.DataFrame({
            "code": ["600001", "600001"],
            "year": [2024, 2025],
            "roe": [12.0, 15.0],
            "gross_margin": [38.0, 40.0],
            "revenue_growth": [8.0, 10.0],
            "profit_growth": [9.0, 12.0],
            "revenue": [9e8, 1e9],
            "profit": [float("nan"), 1.2e8],
            "cf_ps": [0.8, 1.0],
        })

    monkeypatch.setattr(stocks_router, "fetch_financial_data", fake_fetch)
    client = TestClient(app)
    resp = client.get("/api/stocks/600001/financial")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 2
    assert data[0]["quarter"] == "2025年报"
    assert data[1]["quarter"] == "2024年报"
    assert data[1]["profit"] is None  # NaN → None
