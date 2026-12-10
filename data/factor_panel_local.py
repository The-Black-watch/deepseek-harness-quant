# -*- coding: utf-8 -*-
"""data/factor_panel_local.py — 本地因子面板（相关性/生命周期的共用数据层）

背景（2026-12-10）：
    因子页的「相关性 / 生命周期」原本读的是**外部因子池管线**产出的
    `data/factorpool/output/factor_corr_*.json` / `factor_lifecycle_*.json`。
    那两个文件在本仓库里没有任何产出脚本（外部管线不在开源包内）→ 页面永久空白。
    本模块用**本地行情库**自建：不依赖外部管线，也不依赖财报数据。

设计：
    · 只读本地 bars.db（经 data.db.ro_connect，写锁排队，数据更新期间也能读）
    · 因子函数全部向量化（pandas），一次算 24 个月频/日频因子
    · 面板 日期 × 股票（宽表），列名统一 600519.SH

用法：
    from data.factor_panel_local import load_panels, compute_factors
    panels = load_panels(start="2024-01-01")
    factors = compute_factors(panels)      # {name: DataFrame(date × code)}
"""
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import numpy as np
import pandas as pd

from data.cache import DEFAULT_DB, CACHE_DIR


def _ro(db=None):
    from data.db import ro_connect
    return ro_connect(str(db or DEFAULT_DB), timeout=30)


def load_panels(start="2023-01-01", end=None, min_codes=200, fields=None):
    """读本地行情 → {字段: DataFrame(date × code)}

    · 双库合并（主库 + 增量库，增量优先）
    · 只用 qfq；剔除前缀式代码（SH.600519 是抓取脚本的中间格式）
    """
    fields = fields or ["open", "high", "low", "close", "preclose", "volume", "amount", "turn"]
    cols = ", ".join(["code", "date"] + fields)
    frames = []
    dbs = [DEFAULT_DB]
    try:
        dbs += sorted(CACHE_DIR.glob("bars_incr*.db"))[-3:]
    except Exception:
        pass
    for db in dbs:
        if not Path(db).exists():
            continue
        try:
            con = _ro(db)
            sql = (f"SELECT {cols} FROM daily_bar WHERE adjust='qfq' AND date>=? "
                   "AND code NOT LIKE 'SH.%' AND code NOT LIKE 'SZ.%' AND code NOT LIKE 'BJ.%'")
            params = [start]
            if end:
                sql += " AND date<=?"
                params.append(end)
            df = pd.read_sql_query(sql, con, params=params)
            con.close()
            if len(df):
                frames.append(df)
        except Exception as e:
            print(f"  ⚠ 读取 {Path(db).name} 失败：{type(e).__name__}: {str(e)[:70]}")
    if not frames:
        raise SystemExit("行情库为空（先跑 python main.py update 或 data/fetch_today_bulk.py）")
    df = pd.concat(frames, ignore_index=True).drop_duplicates(["code", "date"], keep="last")
    df["date"] = pd.to_datetime(df["date"])
    df["code"] = df["code"].str.upper()
    # 只保留成交日有量、价格有效的记录
    df = df[(df["close"] > 0) & (df["volume"] > 0)]
    # 覆盖不足的日历日剔除（残缺日会把面板拉稀）
    per_day = df.groupby("date")["code"].nunique()
    good_days = per_day[per_day >= min_codes].index
    df = df[df["date"].isin(good_days)]
    out = {}
    for f in fields:
        out[f] = df.pivot(index="date", columns="code", values=f).sort_index()
    return out


def compute_factors(panels):
    """面板 → {因子名: DataFrame(date × code)}（全部为"越大越强"的原始定义，不预设方向）"""
    close = panels["close"]
    high = panels.get("high")
    low = panels.get("low")
    vol = panels["volume"]
    amount = panels.get("amount")
    turn = panels.get("turn")
    ret1 = close.pct_change()

    F = {}
    # ---- 动量/反转 ----
    F["mom_20"] = close / close.shift(20) - 1
    F["mom_60"] = close / close.shift(60) - 1
    F["mom_120"] = close / close.shift(120) - 1
    F["reversal_5"] = -(close / close.shift(5) - 1)          # 短期反转（取负号=越弱越强）
    # ---- 波动/风险 ----
    F["lowvol_60"] = -ret1.rolling(60).std() * np.sqrt(252)   # 低波为正
    F["downside_vol_60"] = -ret1.where(ret1 < 0).rolling(60).std() * np.sqrt(252)
    if high is not None and low is not None:
        tr = pd.concat([(high - low).stack(), (high - close.shift()).abs().stack(),
                        (low - close.shift()).abs().stack()], axis=1).max(axis=1).unstack()
        F["atr_20"] = -(tr.rolling(20).mean() / close)         # 单位波动越小越好
    # ---- 位置/趋势 ----
    roll_max = close.rolling(250, min_periods=60).max()
    F["near_high_250"] = -(close / roll_max - 1)              # 距 52 周高点越近越强
    ma50 = close.rolling(50).mean()
    ma200 = close.rolling(200, min_periods=100).mean()
    F["ma_diff_50"] = close / ma50 - 1
    F["ma_diff_200"] = close / ma200 - 1
    F["trend_slope_20"] = ma50 / ma50.shift(20) - 1
    # ---- 量能/流动性 ----
    F["vol_ratio_20"] = vol / vol.rolling(20).mean()
    F["vol_std_20"] = vol.rolling(20).std() / vol.rolling(20).mean()
    if amount is not None:
        amt = amount.replace(0, np.nan)
        F["amihud_20"] = -(ret1.abs() / amt).rolling(20).mean() * 1e9   # 流动性越好越强
    if turn is not None:
        F["turn_20"] = turn.rolling(20).mean()
        F["turn_std_20"] = -turn.rolling(20).std()
        F["turn_mid_prox"] = -(turn.rolling(20).mean() - turn.rolling(120, min_periods=40).median()).abs()
    # ---- 分布/彩票 ----
    F["max_ret_20"] = ret1.rolling(20).max()
    F["skew_20"] = -ret1.rolling(20).skew()
    F["kurt_20"] = -ret1.rolling(20).kurt()
    # ---- 相对强弱 ----
    r20 = close / close.shift(20) - 1
    F["rps_120"] = r20.rolling(120, min_periods=40).rank(pct=True)
    # 清理：全 NaN 的因子剔除
    return {k: v for k, v in F.items() if isinstance(v, pd.DataFrame) and v.notna().sum().sum() > 0}


def cross_section(factors, date, min_n=200):
    """取某日横截面 → DataFrame(index=code, columns=factor)"""
    row = {}
    for name, df in factors.items():
        if date not in df.index:
            continue
        s = df.loc[date].dropna()
        if len(s) >= min_n:
            row[name] = s
    if not row:
        return pd.DataFrame()
    return pd.DataFrame(row)


def month_ends(index, n=None):
    """面板索引里的月末交易日列表"""
    s = pd.Series(list(index), index=index)
    me = s.groupby([s.index.year, s.index.month]).max()
    out = [d for d in me.tolist() if d in index]
    return out[-n:] if n else out
