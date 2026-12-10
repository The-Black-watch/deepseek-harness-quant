# -*- coding: utf-8 -*-
"""用免费 baostock 接口下载真实 A 股日线，写入决策台的 bars.db。
带登录重试，绕过 baostock 偶发抖动。仅用免费源，不依赖 Tushare token。
"""
import sys, time, random
from pathlib import Path
from datetime import datetime

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import baostock as bs
import pandas as pd
from data.cache import DailyCache

# 主流沪深 A 股（覆盖面广，含各板块龙头）
CODES = [
    "sh.600519","sh.600036","sh.601318","sh.600030","sh.600887","sh.600276",
    "sh.601899","sh.600900","sh.601012","sh.603259","sh.600309","sh.601888",
    "sh.600438","sh.601138","sh.600690","sh.603501","sh.600745","sh.601166",
    "sh.600000","sh.601088","sh.600028","sh.601668","sh.600585","sh.600050",
    "sh.601288","sh.601398","sh.600104","sh.600196","sh.601857","sh.603288",
    "sz.000001","sz.000858","sz.000333","sz.000651","sz.000002","sz.002594",
    "sz.300750","sz.000725","sz.002415","sz.000063","sz.002475","sz.300059",
    "sz.000568","sz.002304","sz.000538","sz.300124","sz.002230","sz.000100",
    "sz.002027","sz.300760","sz.000768","sz.600519","sz.002142","sz.300274",
    "sz.000776","sz.002371","sz.300308","sz.601127","sz.688981","sh.688111",
]

START = "2024-01-01"
END = datetime.now().strftime("%Y-%m-%d")

def login_retry(max_try=8):
    for i in range(max_try):
        lg = bs.login()
        if lg.error_code == "0":
            return True
        print(f"  登录重试 {i+1}/{max_try}: {lg.error_code} {lg.error_msg}", flush=True)
        time.sleep(1.5 + random.random())
    return False

def fetch_one(code):
    """返回 DataFrame 或 None，带重试"""
    cols = "date,code,open,high,low,close,preclose,volume,amount,turn,pctChg"
    for i in range(4):
        rs = bs.query_history_k_data_plus(code, cols, start_date=START, end_date=END,
                                          frequency="d", adjustflag="2")
        if rs.error_code == "0":
            rows = []
            while rs.next():
                rows.append(rs.get_row_data())
            if rows:
                df = pd.DataFrame(rows, columns=[c.lower() for c in cols.split(",")])
                return df
            return None
        print(f"  {code} 查询重试 {i+1}: {rs.error_code} {rs.error_msg}", flush=True)
        time.sleep(1.0 + random.random())
        if not login_retry():
            return None
    return None

def main():
    # 决策台通过 LWQUANT_CACHE_DIR=data/demo 读取，实际读 data/demo/bars.db
    # 显式传 db_path 走单库模式，直接写主库，避免 incr 库分流
    cache = DailyCache(db_path=str(BASE / "data" / "demo" / "bars.db"))
    ok, fail = 0, 0
    if not login_retry():
        print("无法登录 baostock，退出", flush=True)
        sys.exit(1)
    for idx, code in enumerate(CODES, 1):
        if code.startswith("sz.600519"):  # 去重笔误
            continue
        df = fetch_one(code)
        if df is None or df.empty:
            fail += 1
            print(f"[{idx}/{len(CODES)}] {code} 失败", flush=True)
            continue
        std = code[:2].upper() + "." + code[3:]  # sh.600519 -> SH.600519
        try:
            # 列名转成项目期望：pctchg -> pct_chg
            df = df.rename(columns={"pctchg": "pct_chg"})
            cache.put_daily(std, df, adjust="qfq", source="baostock")
            ok += 1
            print(f"[{idx}/{len(CODES)}] {std} OK {len(df)}行 最新{df['date'].iloc[-1]}", flush=True)
        except Exception as e:
            fail += 1
            print(f"[{idx}/{len(CODES)}] {std} 写库失败: {e}", flush=True)
        time.sleep(0.3)
    bs.logout()
    print(f"\n完成: 成功 {ok}, 失败 {fail}", flush=True)
    print(f"bars.db: {BASE/'data'/'bars.db'}", flush=True)

if __name__ == "__main__":
    main()
