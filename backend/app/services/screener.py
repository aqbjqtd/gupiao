"""五维因子筛选引擎"""

import logging
from typing import List, Dict, Tuple
import pandas as pd
import numpy as np

from app.database import ScreenResult, async_session
from app.config import settings
from sqlalchemy import select

logger = logging.getLogger(__name__)

# 金融行业关键词
FINANCIAL_KEYWORDS = r"银行|证券|保险|信托|期货|租赁|AMC|金融|基金|人保|太保|金租|人寿|财险|再保险|投资保险"

# 名称含金融关键词但并非金融行业的例外（如“金融街”是房地产开发，不是金融公司）。
# 行业字段缺失（新浪/腾讯降级源）时按名称兜底过滤，白名单豁免。
FINANCIAL_NAME_WHITELIST = {"金融街"}

# 因子权重
FACTOR_WEIGHTS = {
    "quality": 0.35,
    "dividend": 0.20,
    "value": 0.20,
    "growth": 0.15,
    "momentum": 0.10,
}

SUB_WEIGHTS = {
    "quality": {"roe": 0.40, "gross_margin": 0.35, "cf_quality": 0.25},
    # 分红持续性：akshare stock_history_dividend 仅提供"年均股息"聚合值，
    # 无法计算真实连续分红年数，故以年均股息强度(dividend_strength)作为可持续性代理。
    "dividend": {"dividend_yield": 0.60, "dividend_strength": 0.40},
    "value": {"pe": 0.50, "pb": 0.30, "ps": 0.20},
    "growth": {"revenue_growth": 0.50, "profit_growth": 0.50},
    "momentum": {"return_60d": 0.60, "turnover_quality": 0.40},
}


def _check_financial(name: str, industry: str) -> bool:
    """检查是否金融股"""
    import re
    name_s = str(name) if name else ""
    industry_s = str(industry) if industry else ""

    # 行业字段可信时以行业为准：行业命中即金融；行业不命中即放行，
    # 避免“金融街”（房地产开发）等名称含“金融”的非金融股被误杀。
    if industry_s:
        return bool(re.search(FINANCIAL_KEYWORDS, industry_s, re.IGNORECASE))

    # 降级源缺少行业字段：名称关键词兜底过滤
    if name_s in FINANCIAL_NAME_WHITELIST:
        return False
    if re.search(FINANCIAL_KEYWORDS, name_s, re.IGNORECASE):
        return True
    return False


def _check_st(name: str) -> bool:
    """检查是否 ST 股"""
    if name and ("ST" in name.upper() or "*ST" in name.upper()):
        return True
    return False


def _winsorize(series: pd.Series, lower: float = 0.01, upper: float = 0.99) -> pd.Series:
    """缩尾处理（winsorize）：将极端值截断到指定分位数"""
    low_q = series.quantile(lower)
    high_q = series.quantile(upper)
    return series.clip(lower=low_q, upper=high_q)


def _percentile_rank(series: pd.Series) -> pd.Series:
    """百分位排名（0-100），NaN 保持 NaN"""
    if series.dropna().empty:
        return pd.Series(np.nan, index=series.index)
    ranks = series.rank(method="average", pct=True) * 100
    return ranks


def _reverse_percentile_rank(series: pd.Series) -> pd.Series:
    """反向百分位排名（越低越好），0-100"""
    if series.dropna().empty:
        return pd.Series(np.nan, index=series.index)
    ranks = (1 - series.rank(method="average", pct=True)) * 100
    return ranks


def _value_factor_series(series: pd.Series) -> pd.Series:
    """估值因子预处理：封顶缩尾 + 非正值（亏损/资不抵债）排最差。

    负 PE/PB/PS 在反向百分位排名中会垫底得满分，必须剔除：
    将非正值置为大于所有有效值的占位，使反向排名得 0 分。
    NaN 保持 NaN（该股估值分缺失 → 总分 NaN → 不入选）。
    """
    series = pd.Series(series)  # 归一化（df[] 可能被类型检查器判为 DataFrame）
    q95 = series.quantile(0.95)
    if pd.isna(q95):
        return series
    capped = series.clip(upper=q95)
    return capped.mask(capped <= 0, q95 * 1.5)


def _turnover_quality_score(tr: pd.Series) -> pd.Series:
    """换手率 U 型打分：最优区间 [0.5%, 20%] 高分带，两侧线性衰减。

    低于 0.5% 视为流动性差，高于 20% 视为过度投机：
      0   → 0 分，0.5 → 0.5（低端线性爬升）
      20  → 20，40 → 0，更高归零（高端线性衰减）
    返回值参与百分位排名（越高越好），单调保证远离区间得分越低。
    """
    vals = tr.to_numpy()
    low = vals < 0.5
    high = vals > 20
    out = vals.copy()
    out[low] = vals[low]  # 0→0, 0.5→0.5
    out[high] = np.clip(20 - (vals[high] - 20), 0, 20)  # 20→20, 40→0
    return pd.Series(out, index=tr.index)


def run_screener(spot_df: pd.DataFrame, fin_df: pd.DataFrame,
                 div_df: pd.DataFrame) -> pd.DataFrame:
    """五维选股主流程：合并数据 → 硬过滤 → 评分 → TopN"""
    logger.info("=== 开始五维筛选 ===")

    # ---------- 1. 数据合并 ----------
    # 保留下游需要的列
    spot_cols = ["code", "name", "price", "change_pct", "pe", "pb", "market_cap",
                 "industry", "turnover_rate", "high_60d"]
    spot_df = spot_df[[c for c in spot_cols if c in spot_df.columns]].copy()

    # 财报取最新一期（按报告年份倒序，每组取第一条）
    if "year" in fin_df.columns:
        fin_latest = (
            fin_df.sort_values(["code", "year"], ascending=[True, False])
            .groupby("code").first().reset_index()
        )
    else:
        fin_latest = fin_df.sort_values("code").groupby("code").first().reset_index()
    fin_cols = ["code", "roe", "gross_margin", "revenue_growth",
                "profit_growth", "revenue", "cf_ps"]
    fin_latest = fin_latest[[c for c in fin_cols if c in fin_latest.columns]]

    # 分红数据：取各股年均股息均值
    div_agg = div_df.groupby("code")["avg_dividend_per_10"].mean().reset_index()
    div_agg.rename(columns={"avg_dividend_per_10": "avg_dividend"}, inplace=True)

    # 合并
    merged = spot_df.merge(fin_latest, on="code", how="left")
    merged = merged.merge(div_agg, on="code", how="left")

    # PS = 市值 / 营收（市值单位为亿元，营收单位为元）
    merged["ps"] = merged["market_cap"] * 1e8 / merged["revenue"]
    # 缺失营收数据时回退用 PE 近似（避免估值因子整列 NaN）
    bad_ps = merged["ps"].isna() | np.isinf(merged["ps"])
    merged["ps"] = merged["ps"].where(~bad_ps, merged["pe"])

    # ---------- 2. 硬过滤 ----------
    logger.info("应用硬过滤条件……")
    mask = pd.Series(True, index=merged.index)

    # ST 过滤
    st_mask = merged["name"].apply(lambda x: not _check_st(str(x)))
    mask = mask & st_mask

    # 金融股过滤
    fin_mask = merged.apply(
        lambda r: not _check_financial(str(r.get("name", "")), str(r.get("industry", ""))),
        axis=1
    )
    mask = mask & fin_mask

    # ROE ≥ 5%
    mask = mask & (merged["roe"].fillna(-1) >= settings.min_roe)

    # 股息率计算后过滤
    merged["dividend_yield"] = merged["avg_dividend"].fillna(0) / 10.0 / merged["price"].fillna(1) * 100
    mask = mask & (merged["dividend_yield"] >= settings.min_dividend_yield)

    # 市值 ≥ 50 亿
    mask = mask & (merged["market_cap"].fillna(0) >= settings.min_market_cap)

    filtered = merged[mask].copy()
    logger.info(f"硬过滤后剩余 {len(filtered)} 只股票")

    if filtered.empty:
        logger.warning("硬过滤后无股票剩余！")
        return pd.DataFrame()

    # ---------- 3. 增长率缩尾处理 ----------
    for col in ["revenue_growth", "profit_growth", "roe"]:
        if col in filtered.columns:
            filtered[col] = _winsorize(filtered[col].astype(float))

    # ---------- 4. 计算评分 ----------
    scores = _calculate_scores(filtered)
    filtered["quality_score"] = scores["quality"]
    filtered["dividend_score"] = scores["dividend"]
    filtered["value_score"] = scores["value"]
    filtered["growth_score"] = scores["growth"]
    filtered["momentum_score"] = scores["momentum"]
    filtered["total_score"] = (
        scores["quality"] * FACTOR_WEIGHTS["quality"]
        + scores["dividend"] * FACTOR_WEIGHTS["dividend"]
        + scores["value"] * FACTOR_WEIGHTS["value"]
        + scores["growth"] * FACTOR_WEIGHTS["growth"]
        + scores["momentum"] * FACTOR_WEIGHTS["momentum"]
    )

    # 排序取 Top N
    filtered = filtered.sort_values("total_score", ascending=False).head(settings.top_n).reset_index(drop=True)
    filtered["rank"] = filtered.index + 1

    logger.info(f"筛选完成，Top {len(filtered)} 总评分最高: {filtered.iloc[0]['name']} ({filtered.iloc[0]['total_score']:.1f})")
    return filtered


def _calculate_scores(df: pd.DataFrame) -> Dict[str, pd.Series]:
    """计算五个维度的评分"""
    result = {}

    # ---- 质量评分（越高越好） ----
    roe_score = _percentile_rank(df["roe"].fillna(df["roe"].median()))
    gm_score = _percentile_rank(df["gross_margin"].fillna(df["gross_margin"].median()))
    if df["cf_ps"].notna().any():
        cf_score = _percentile_rank(df["cf_ps"].fillna(df["cf_ps"].median()))
    else:
        # 现金流数据缺失时回退用 ROE 近似
        cf_score = roe_score
    result["quality"] = (roe_score * SUB_WEIGHTS["quality"]["roe"]
                         + gm_score * SUB_WEIGHTS["quality"]["gross_margin"]
                         + cf_score * SUB_WEIGHTS["quality"]["cf_quality"])

    # ---- 分红评分（越高越好） ----
    dy_score = _percentile_rank(df["dividend_yield"].fillna(0))
    # 分红强度：年均股息均值（元/10股）的百分位，作为分红持续性代理
    div_strength = _percentile_rank(df["avg_dividend"].fillna(0))
    result["dividend"] = (dy_score * SUB_WEIGHTS["dividend"]["dividend_yield"]
                          + div_strength * SUB_WEIGHTS["dividend"]["dividend_strength"])

    # ---- 估值评分（越低越好） ----
    pe_score = _reverse_percentile_rank(_value_factor_series(df["pe"]))
    pb_score = _reverse_percentile_rank(_value_factor_series(df["pb"]))
    ps_col = df["ps"] if df["ps"].notna().any() else df["pe"]
    ps_score = _reverse_percentile_rank(_value_factor_series(ps_col))
    result["value"] = (pe_score * SUB_WEIGHTS["value"]["pe"]
                       + pb_score * SUB_WEIGHTS["value"]["pb"]
                       + ps_score * SUB_WEIGHTS["value"]["ps"])

    # ---- 成长评分（越高越好） ----
    rev_score = _percentile_rank(df["revenue_growth"].fillna(df["revenue_growth"].median()))
    pro_score = _percentile_rank(df["profit_growth"].fillna(df["profit_growth"].median()))
    result["growth"] = (rev_score * SUB_WEIGHTS["growth"]["revenue_growth"]
                        + pro_score * SUB_WEIGHTS["growth"]["profit_growth"])

    # ---- 动量评分 ----
    # high_60d（60日涨跌幅）全缺失时（新浪降级源无此字段）：
    # 静默 fillna(0) 会让全部股票并列，动量子因子失效。
    # 降级用当日涨跌幅 change_pct 近似，并打日志。
    ret60_raw = pd.Series(df["high_60d"])
    if bool(ret60_raw.notna().any()):
        ret60_score = _percentile_rank(ret60_raw.fillna(0))
    else:
        logger.warning("high_60d 全部缺失（新浪降级源），动量子因子降级用 change_pct 近似")
        ret60_score = _percentile_rank(pd.Series(df["change_pct"]).fillna(0))
    tr = pd.Series(df["turnover_rate"]).fillna(0)
    # 换手率质量：U 型打分，最优区间 0.5-20%，两侧线性衰减
    tr_score = _percentile_rank(_turnover_quality_score(tr))
    result["momentum"] = (ret60_score * SUB_WEIGHTS["momentum"]["return_60d"]
                          + tr_score * SUB_WEIGHTS["momentum"]["turnover_quality"])

    return result


async def save_results(df: pd.DataFrame):
    """将筛选结果存入数据库"""
    if df.empty:
        return
    async with async_session() as session:
        # 清空旧结果
        from sqlalchemy import delete as sa_delete
        await session.execute(sa_delete(ScreenResult))

        for _, row in df.iterrows():
            record = ScreenResult(
                code=row.get("code", ""),
                name=row.get("name", ""),
                industry=row.get("industry", None),
                price=_safe_float(row.get("price")),
                change_pct=_safe_float(row.get("change_pct")),
                pe=_safe_float(row.get("pe")),
                pb=_safe_float(row.get("pb")),
                roe=_safe_float(row.get("roe")),
                revenue_growth=_safe_float(row.get("revenue_growth")),
                profit_growth=_safe_float(row.get("profit_growth")),
                gross_margin=_safe_float(row.get("gross_margin")),
                dividend_yield=_safe_float(row.get("dividend_yield")),
                market_cap=_safe_float(row.get("market_cap")),
                total_score=_safe_float(row.get("total_score")),
                quality_score=_safe_float(row.get("quality_score")),
                dividend_score=_safe_float(row.get("dividend_score")),
                value_score=_safe_float(row.get("value_score")),
                growth_score=_safe_float(row.get("growth_score")),
                momentum_score=_safe_float(row.get("momentum_score")),
                rank=int(row.get("rank", 0)),
            )
            session.add(record)
        await session.commit()
    logger.info(f"筛选结果已保存 {len(df)} 条记录到数据库")


def _safe_float(val, default=None):
    if val is None:
        return default
    try:
        v = float(val)
        if np.isnan(v) or np.isinf(v):
            return default
        return round(v, 4)
    except (ValueError, TypeError):
        return default
