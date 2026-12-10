# -*- coding: utf-8 -*-
"""data/build_index_bars.py — 用 akshare 免费接口补指数数据到 bars.db + 生成择时 parquet

原版 traffic_light.py 的 _ensure_parquet 用 baostock（本环境被黑名单），
本脚本用 akshare 免费接口替代：
  - stock_zh_index_daily(sh000300) → 沪深300 日线
  - 写入 data/demo/bars.db：code='SH.000300', adjust='none'（择时/基准回测读它）
  - 生成 output/hs300_monthly.parquet（月末收盘，traffic_light 读它）

用法：python data/build_index_bars.py
"""
import os
import sqlite3
import time
from pathlib import Path

for k in ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"]:
    os.environ.pop(k, None)

BASE = Path(__file__).resolve().parent.parent
CACHE = Path(os.environ.get("LWQUANT_CACHE_DIR", str(BASE / "data" / "cache")))
BARS = CACHE / "bars.db"
OUT = BASE / "output"


def main():
    import akshare as ak
    import pandas as pd

    print("[1/3] 拉取沪深300指数日线（akshare 免费）...")
    t = time.time()
    d = ak.stock_zh_index_daily(symbol="sh000300")
    print(f"      {len(d)} 行，{time.time()-t:.1f}s，范围 {d['date'].iloc[0]} ~ {d['date'].iloc[-1]}")
    d["date"] = pd.to_datetime(d["date"]).dt.strftime("%Y-%m-%d")

    print("[2/3] 写入 bars.db（code=SH.000300, adjust=none）...")
    con = sqlite3.connect(str(BARS))
    con.execute("DELETE FROM daily_bar WHERE code='SH.000300'")
    rows = []
    prev = None
    for _, r in d.iterrows():
        close = float(r["close"])
        op = float(r["open"]) if pd.notna(r["open"]) else close
        hi = float(r["high"]) if pd.notna(r["high"]) else close
        lo = float(r["low"]) if pd.notna(r["low"]) else close
        vol = float(r["volume"]) if pd.notna(r["volume"]) else 0.0
        pct = (close / prev - 1) * 100 if prev else 0.0
        rows.append(("SH.000300", r["date"], op, hi, lo, close, prev or close,
                     vol, 0.0, 0.0, round(pct, 4), 0, "none", "akshare"))
        prev = close
    con.executemany("""INSERT OR REPLACE INTO daily_bar
        (code,date,open,high,low,close,preclose,volume,amount,turn,pct_chg,is_st,adjust,source)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", rows)
    con.commit()
    n = con.execute("SELECT COUNT(*) FROM daily_bar WHERE code='SH.000300'").fetchone()[0]
    print(f"      写入 {n} 行")
    con.close()

    print("[3/3] 生成 hs300_monthly.parquet（月末收盘）...")
    OUT.mkdir(parents=True, exist_ok=True)
    dd = d.copy()
    dd["date"] = pd.to_datetime(dd["date"])
    dd["close"] = dd["close"].astype(float)
    dd = dd.set_index("date")
    monthly = dd["close"].resample("ME").last().to_frame()
    monthly.to_parquet(OUT / "hs300_monthly.parquet")
    print(f"      月末序列 {len(monthly)} 点 → {OUT / 'hs300_monthly.parquet'}")


if __name__ == "__main__":
    main()
