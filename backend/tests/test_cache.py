"""缓存层单元测试（真实 SQLite 临时库）。"""

import asyncio

from sqlalchemy import select

from app.database import StockCache, async_session
from app.services.cache import get_cache, get_cache_stale, set_cache


def _run(coro):
    return asyncio.run(coro)


def test_set_and_get_cache_roundtrip():
    """写入后可读回（JSON 序列化保持结构）。"""
    _run(set_cache("spot", [{"code": "600001", "price": 10.5}], 3600))
    data = _run(get_cache("spot"))
    assert data == [{"code": "600001", "price": 10.5}]


def test_get_cache_expired_returns_none_stale_still_readable():
    """过期缓存：get_cache 返回 None，get_cache_stale 仍可读（兜底用）。"""
    _run(set_cache("spot", [{"v": 1}], -1))  # 负 TTL = 立即过期
    assert _run(get_cache("spot")) is None
    assert _run(get_cache_stale("spot")) == [{"v": 1}]


def test_set_cache_replaces_old_record():
    """同类型只保留最新一条。"""
    _run(set_cache("spot", [{"v": 1}], 3600))
    _run(set_cache("spot", [{"v": 2}], 3600))

    async def _count():
        async with async_session() as session:
            result = await session.execute(select(StockCache))
            return len(result.scalars().all())

    assert _run(_count()) == 1
    assert _run(get_cache("spot")) == [{"v": 2}]


def test_get_cache_missing_type_returns_none():
    assert _run(get_cache("no_such_type")) is None
    assert _run(get_cache_stale("no_such_type")) is None


def test_cache_types_are_independent():
    """不同 cache_type 互不影响。"""
    _run(set_cache("spot", [{"k": "spot"}], 3600))
    _run(set_cache("financial_v2", [{"k": "fin"}], 3600))
    assert _run(get_cache("spot")) == [{"k": "spot"}]
    assert _run(get_cache("financial_v2")) == [{"k": "fin"}]
