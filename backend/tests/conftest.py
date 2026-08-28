"""pytest 共享配置：测试数据库隔离。

必须在任何 app.* import 之前设置 DATABASE_URL 指向临时文件，
避免测试污染真实 data/gupiao.db。
"""

import asyncio
import os
import pathlib
import tempfile

# 先设置环境变量，再导入 app 模块
_tmpdir = pathlib.Path(tempfile.mkdtemp(prefix="gupiao-test-"))
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_tmpdir / 'test.db'}"

import pytest  # noqa: E402

from sqlalchemy import delete as sa_delete  # noqa: E402

from app.database import Base, engine, async_session, StockCache, ScreenResult  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_db():
    """每个测试前建表 + 清空数据表，保证用例隔离。"""
    async def _clean():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_session() as session:
            await session.execute(sa_delete(StockCache))
            await session.execute(sa_delete(ScreenResult))
            await session.commit()

    asyncio.run(_clean())
    yield
