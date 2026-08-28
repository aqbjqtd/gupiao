"""APScheduler 定时任务调度"""

import time
import logging
from datetime import datetime
from typing import Optional

import akshare as ak
import pandas as pd
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import settings
from app.services.data_fetcher import fetch_spot_data, fetch_financial_data, fetch_dividend_data
from app.services.rate_limit import run_akshare
from app.services.screener import run_screener, save_results

logger = logging.getLogger(__name__)

# 全局调度器
scheduler = AsyncIOScheduler()

# 刷新状态
_refresh_status: dict = {
    "is_running": False,
    "last_refresh": None,
    "message": "",
}
# 防抖：两次全刷新之间至少间隔 5 分钟
_last_full_attempt: float = 0.0
_MIN_REFRESH_COOLDOWN = 300  # 5 分钟

# 交易日历缓存：akshare 官方交易日历（含节假日/调休），加载失败回退“周一~周五”近似
_trade_dates: Optional[set[str]] = None
_trade_dates_loading = False


async def _ensure_trade_dates():
    """懒加载 A 股交易日历，供定时任务跳过节假日。"""
    global _trade_dates, _trade_dates_loading
    if _trade_dates is not None or _trade_dates_loading:
        return
    _trade_dates_loading = True
    try:
        df = await run_akshare(ak.tool_trade_date_hist_sina)
        if df is not None and not df.empty and "trade_date" in df.columns:
            _trade_dates = set(pd.to_datetime(df["trade_date"]).dt.strftime("%Y-%m-%d"))
            logger.info(f"交易日历已加载：{len(_trade_dates)} 个交易日")
        else:
            logger.warning("交易日历返回空数据，定时刷新回退工作日判断")
    except Exception as e:
        logger.warning(f"交易日历加载失败，定时刷新回退工作日判断: {e}")
    finally:
        _trade_dates_loading = False


def is_trading_day(d: Optional[datetime] = None) -> bool:
    """判断是否为 A 股交易日；交易日历未加载时按周一~周五近似。"""
    d = d or datetime.now()
    if _trade_dates is not None:
        return d.strftime("%Y-%m-%d") in _trade_dates
    return d.weekday() < 5


async def _scheduled_refresh():
    """定时刷新入口：先跳过非交易日，再执行完整刷新。"""
    await _ensure_trade_dates()
    if not is_trading_day():
        logger.info("今天非 A 股交易日，跳过定时刷新")
        return
    await run_full_refresh()


async def run_full_refresh():
    """执行完整数据刷新：行情 → 财报 → 分红 → 筛选"""
    global _refresh_status, _last_full_attempt
    if _refresh_status["is_running"]:
        logger.warning("刷新任务已在运行，跳过")
        return

    # 防抖：距上次全量刷新不足 5 分钟则跳过
    now = time.monotonic()
    if now - _last_full_attempt < _MIN_REFRESH_COOLDOWN:
        remaining = int(_MIN_REFRESH_COOLDOWN - (now - _last_full_attempt))
        logger.warning(f"距上次刷新仅 {remaining}s，跳过（冷却期 {_MIN_REFRESH_COOLDOWN}s）")
        _refresh_status["message"] = f"冷却中（{remaining}s 后可重试）"
        return

    _last_full_attempt = now
    _refresh_status["is_running"] = True
    _refresh_status["message"] = "正在获取数据……"
    logger.info("=== 开始自动数据刷新 ===")

    try:
        # 1. 获取实时行情（每日必拉，收盘后价格已变）
        spot_df = await fetch_spot_data(force=True)
        if spot_df is None or spot_df.empty:
            _refresh_status["message"] = "获取行情失败"
            return

        # 2. 财报（季度数据，缓存未过期则不重复拉取）
        fin_df = await fetch_financial_data(force=False)
        if fin_df is None or fin_df.empty:
            _refresh_status["message"] = "获取财报失败"
            return

        # 3. 分红（年度数据，缓存未过期则不重复拉取）
        div_df = await fetch_dividend_data(force=False)
        if div_df is None or div_df.empty:
            _refresh_status["message"] = "获取分红失败"
            return

        # 4. 运行五维筛选
        _refresh_status["message"] = "正在计算因子评分……"
        result = run_screener(spot_df, fin_df, div_df)

        # 5. 保存结果
        await save_results(result)
        _refresh_status["last_refresh"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        _refresh_status["message"] = "刷新完成"

        logger.info(f"=== 数据刷新完成，共筛选 {len(result)} 只股票 ===")
    except Exception as e:
        logger.error(f"刷新失败: {e}", exc_info=True)
        _refresh_status["message"] = f"刷新失败: {str(e)}"
    finally:
        _refresh_status["is_running"] = False


def start_scheduler():
    """启动 APScheduler"""
    # 开盘前刷新（工作日 9:20，集合竞价后——当天买入者第一决策点）
    scheduler.add_job(
        _scheduled_refresh,
        CronTrigger(hour=9, minute=20, day_of_week='mon-fri'),
        id="premarket_refresh",
        replace_existing=True,
    )
    logger.info("定时任务已注册：工作日 9:20 开盘前刷新")

    # 午盘刷新（工作日 11:30 午盘收盘）
    scheduler.add_job(
        _scheduled_refresh,
        CronTrigger(hour=11, minute=30, day_of_week='mon-fri'),
        id="morning_refresh",
        replace_existing=True,
    )
    logger.info("定时任务已注册：工作日 11:30 午盘刷新")

    # 尾盘前刷新（工作日 14:30，尾盘方向定型前——当天买入者最后决策点）
    scheduler.add_job(
        _scheduled_refresh,
        CronTrigger(hour=14, minute=30, day_of_week='mon-fri'),
        id="afternoon_refresh",
        replace_existing=True,
    )
    logger.info("定时任务已注册：工作日 14:30 尾盘前刷新")

    scheduler.start()
    logger.info("调度器已启动（首次刷新由应用 lifespan 中的 _initial_refresh 延迟 5s 执行）")


async def shutdown_scheduler():
    """关闭调度器"""
    scheduler.shutdown(wait=False)


def get_refresh_status() -> dict:
    """获取刷新状态"""
    return _refresh_status.copy()
