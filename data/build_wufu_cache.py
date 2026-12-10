# -*- coding: utf-8 -*-
"""data/build_wufu_cache.py — 用 akshare 免费接口生成五福轮动的 parquet 缓存

开源包缺私有因子池组件，本脚本用真实历史数据生成：
  - wufu_idx.parquet : 4 指数（沪深300/中小综指/创业板指/中证A500）
  - wufu_etf.parquet : 9 ETF 代理池（黄金/纳指/标普500/日经/德国/有色/豆粕/黄金2/沪深300）
index=日期, columns=标的名, values=收盘价

输出：data/factorpool/output/cache/*.parquet
"""
import os
import time
from pathlib import Path

import pandas as pd

for k in ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"]:
    os.environ.pop(k, None)

BASE = Path(__file__).resolve().parent.parent
CACHE = BASE / "data" / "factorpool" / "output" / "cache"

# 新浪指数/ETF 代码（sh/sz 前缀）
IDX = {"沪深300": "sh000300", "中小综指": "sh000902", "创业板指": "sz399006", "中证A500": "sh000510"}
ETF = {
    "黄金": "sh518880", "纳指": "sh513100", "标普500": "sh513030", "日经": "sh513880",
    "德国": "sh513030", "有色": "sh512400", "豆粕": "sh159985", "黄金2": "sh518880",
    "沪深300": "sh510300",
}


def fetch_series(ak, symbol):
    """返回 Series(index=日期, value=close)"""
    d = ak.stock_zh_index_daily(symbol=symbol)
    if "date" not in d.columns:
        return None
    d["date"] = pd.to_datetime(d["date"])
    return d.set_index("date")["close"].astype(float)


def build(mapping, out_name):
    import akshare as ak
    series = {}
    for name, sym in mapping.items():
        try:
            s = fetch_series(ak, sym)
            if s is not None and len(s) > 30:
                series[name] = s
                print(f"  {name:8s} {sym}: {len(s)} 行")
            else:
                print(f"  {name:8s} {sym}: 数据不足，跳过")
        except Exception as e:
            print(f"  {name:8s} {sym}: FAIL {repr(e)[:60]}")
    if not series:
        print(f"  ⚠ {out_name} 无数据")
        return
    df = pd.DataFrame(series)
    df = df.sort_index().ffill()
    CACHE.mkdir(parents=True, exist_ok=True)
    df.to_parquet(CACHE / out_name)
    print(f"  ✅ {out_name}: {df.shape[0]} 天 × {df.shape[1]} 标的 → {CACHE / out_name}")


def main():
    t = time.time()
    print("[1/2] 四指数 → wufu_idx.parquet")
    build(IDX, "wufu_idx.parquet")
    print("[2/2] 九 ETF → wufu_etf.parquet")
    build(ETF, "wufu_etf.parquet")
    print(f"耗时 {time.time()-t:.1f}s")


if __name__ == "__main__":
    main()
