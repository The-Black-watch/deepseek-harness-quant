# -*- coding: utf-8 -*-
"""data/build_daily_close_pivot.py — 生成收盘价宽表面板 output/daily_close.parquet

背景：data/sector_research.py（板块研究台）与 data/subj_quant_stats.py 都读
      output/daily_close.parquet（日期 × 股票代码 的收盘价宽表），但仓库里没有产出脚本
      → 干净检出时板块研究台必然 500（FileNotFoundError）。

数据流：本地行情库（data/cache.py 唯一读取接口，双库合并）→ 宽表 parquet
  · 只读本地库，不联网（符合「网络只写库、策略只读库」架构）
  · 前复权 qfq，列名统一 600519.SH 格式（与 sector_research 的 _to_bar_code 一致）

用法：
    python data/build_daily_close_pivot.py                # 全量重算
    python data/build_daily_close_pivot.py --start 2021-01-01
    python data/build_daily_close_pivot.py --min-rows 60  # 股票最少有效天数门槛
"""
import argparse
import sqlite3
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import pandas as pd

from data.cache import CACHE_DIR, DEFAULT_DB

OUT = BASE / "output" / "daily_close.parquet"


def _db_paths():
    """主库 + 增量库（增量优先覆盖）"""
    paths = [DEFAULT_DB]
    try:
        from data.cache import INC_DB
        if Path(INC_DB).exists():
            paths.append(Path(INC_DB))
    except Exception:
        pass
    extra = sorted(CACHE_DIR.glob("bars_incr*.db"))
    for p in extra:
        if p not in paths:
            paths.append(p)
    return [p for p in paths if Path(p).exists()]


def build(start=None, feed="qfq", min_rows=60):
    frames = []
    for db in _db_paths():
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)
            sql = "SELECT date, code, close FROM daily_bar WHERE adjust=?"
            params = [feed]
            if start:
                sql += " AND date>=?"
                params.append(start)
            df = pd.read_sql_query(sql, con, params=params)
            con.close()
        except Exception as e:
            print(f"  ⚠ 读取 {db} 失败: {str(e)[:80]}")
            continue
        if len(df):
            frames.append(df)
            print(f"  {Path(db).name}: {len(df)} 行")
    if not frames:
        raise SystemExit("行情库无数据（先跑数据更新：python dev_auto.py --update）")
    df = pd.concat(frames, ignore_index=True).drop_duplicates(["date", "code"], keep="last")
    wide = df.pivot(index="date", columns="code", values="close").sort_index()
    wide.columns = [str(c).upper() for c in wide.columns]
    wide.index = pd.to_datetime(wide.index)
    if min_rows > 1:
        keep = wide.columns[wide.notna().sum() >= min_rows]
        dropped = len(wide.columns) - len(keep)
        wide = wide[keep]
        if dropped:
            print(f"  剔除有效天数 < {min_rows} 的股票 {dropped} 只")
    return wide


def main():
    ap = argparse.ArgumentParser(description="生成 output/daily_close.parquet（收盘价宽表）")
    ap.add_argument("--start", default=None, help="起始日期 YYYY-MM-DD（默认全量）")
    ap.add_argument("--adjust", default="qfq", help="复权口径（默认 qfq）")
    ap.add_argument("--min-rows", type=int, default=60, help="股票最少有效天数（默认 60）")
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()

    t0 = time.time()
    print(f"[1/2] 读取行情库 → 宽表（adjust={a.adjust}, start={a.start or '全量'}）")
    wide = build(a.start, a.adjust, a.min_rows)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    print(f"[2/2] 写 {out}：{wide.shape[0]} 交易日 × {wide.shape[1]} 只股票")
    wide.to_parquet(out)
    print(f"完成，用时 {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
