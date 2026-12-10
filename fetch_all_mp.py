# -*- coding: utf-8 -*-
"""全市场沪深A股最近2年日线下载器（多进程版，规避 akshare mini_racer 线程不安全）。

- 主进程：拉全市场列表 → 分片 → 派给 N 个子进程
- 子进程：每片独立下载（新浪 stock_zh_a_daily），写入自己的分片 sqlite（daily_bar 表），
          进程间完全隔离 V8/mini_racer，杜绝并发崩溃。
- 主进程：等待全部完成 → 合并所有分片到 data/demo/bars.db（按 code+date REPLACE）→ 清理分片。
- 断点续传：以 bar_meta / bars.db 已有 code 判断是否已完成。

用法：
  python fetch_all_mp.py --procs 6 --start 2024-12-10 --end 2026-12-10
"""
import os
for _k in ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"]:
    os.environ.pop(_k, None)

import sys
import time
import argparse
import sqlite3
import multiprocessing as mp
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
DB_PATH = BASE / "data" / "demo" / "bars.db"
SHARD_DIR = BASE / "output" / "shards"
SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_bar (
  code TEXT, date TEXT, open REAL, high REAL, low REAL, close REAL,
  preclose REAL, volume REAL, amount REAL, turn REAL, pct_chg REAL,
  is_st INTEGER, adjust TEXT, source TEXT,
  PRIMARY KEY (code, date, adjust));
CREATE TABLE IF NOT EXISTS bar_meta (
  code TEXT, adjust TEXT, start_date TEXT, end_date TEXT, rows INTEGER, updated_at TEXT,
  PRIMARY KEY (code, adjust));
"""


def load_universe():
    import akshare as ak
    df = ak.stock_zh_a_spot()
    out = {}
    for _, r in df.iterrows():
        code = str(r["代码"]).strip()
        name = str(r["名称"]).strip()
        if code[:2] not in ("sh", "sz"):
            if code[:1] == "6":
                code = "sh" + code
            elif code[:1] in ("0", "3"):
                code = "sz" + code
            else:
                continue
        num = code[2:]
        if not num.startswith(("60", "68", "00", "30")):
            continue
        if num.startswith(("900", "200")):
            continue
        std = code[:2].upper() + "." + num
        out[std] = name
    return out


def worker(args):
    """子进程：下载分片 → 写分片 sqlite。返回 (分片路径, 成功数, 失败数)"""
    shard_id, items, start, end = args
    import pandas as pd
    import akshare as ak
    shard_db = SHARD_DIR / f"shard_{shard_id:02d}.db"
    con = sqlite3.connect(str(shard_db))
    con.executescript(SCHEMA)
    ok = fail = 0
    for std_code, name in items:
        sym = std_code.lower().replace(".", "")
        try:
            df = ak.stock_zh_a_daily(symbol=sym, start_date=start, end_date=end, adjust="qfq")
            if df is None or df.empty:
                fail += 1
                continue
            df = df.copy()
            df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
            df = df.sort_values("date").reset_index(drop=True)
            for c in ("open", "high", "low", "close", "volume", "amount", "turnover"):
                df[c] = pd.to_numeric(df[c], errors="coerce")
            df["preclose"] = df["close"].shift(1)
            df.loc[df.index[0], "preclose"] = df.loc[df.index[0], "open"]
            df["pct_chg"] = (df["close"] - df["preclose"]) / df["preclose"].replace(0, float("nan")) * 100
            df["turn"] = df["turnover"] * 100
            df["is_st"] = 1 if ("ST" in name.upper() or "退" in name) else 0
            rows = []
            for _, r in df.iterrows():
                if pd.isna(r["open"]) or pd.isna(r["close"]):
                    continue
                rows.append((std_code, r["date"], r["open"], r["high"], r["low"], r["close"],
                             r["preclose"], r["volume"], r["amount"], r["turn"], r["pct_chg"],
                             int(r["is_st"]), "qfq", "sina"))
            con.executemany(
                "INSERT OR REPLACE INTO daily_bar "
                "(code,date,open,high,low,close,preclose,volume,amount,turn,pct_chg,is_st,adjust,source) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
            dmin, dmax = df["date"].iloc[0], df["date"].iloc[-1]
            con.execute("INSERT OR REPLACE INTO bar_meta VALUES (?,?,?,?,?,?)",
                        (std_code, "qfq", dmin, dmax, len(rows),
                         time.strftime("%Y-%m-%d %H:%M:%S")))
            ok += 1
        except Exception:
            fail += 1
    con.commit()
    con.close()
    return shard_id, ok, fail


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--procs", type=int, default=6)
    ap.add_argument("--start", default="2024-12-10")
    ap.add_argument("--end", default=datetime.now().strftime("%Y-%m-%d"))
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    SHARD_DIR.mkdir(parents=True, exist_ok=True)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    print(f"[初始化] {args.start}~{args.end}, 进程 {args.procs}, 目标库 {DB_PATH}", flush=True)

    print("[1/3] 拉取全市场列表...", flush=True)
    universe = load_universe()
    print(f"  沪深A股 {len(universe)} 只", flush=True)

    # 断点续传：读已有库里 end_date 达标的 code
    done = set()
    if DB_PATH.exists() and not args.force:
        con = sqlite3.connect(str(DB_PATH))
        try:
            for (c,) in con.execute("SELECT DISTINCT code FROM bar_meta WHERE adjust='qfq' AND end_date>=?",
                                    (args.end,)):
                done.add(c)
        except Exception:
            pass
        con.close()
    todo = [(c, n) for c, n in universe.items() if c not in done]
    print(f"[2/3] 待下载 {len(todo)} 只, 已完成跳过 {len(done)} 只", flush=True)
    if not todo:
        print("无需下载，直接合并/退出", flush=True)
        return

    # 分片
    n = args.procs
    shards = [[] for _ in range(n)]
    for i, it in enumerate(todo):
        shards[i % n].append(it)
    tasks = [(i, shards[i], args.start, args.end) for i in range(n) if shards[i]]

    t0 = time.time()
    print(f"[3/3] 启动 {len(tasks)} 个下载进程...", flush=True)
    with mp.Pool(processes=len(tasks)) as pool:
        results = pool.map(worker, tasks)
    tot_ok = sum(r[1] for r in results)
    tot_fail = sum(r[2] for r in results)
    print(f"  下载完成: 成功 {tot_ok}, 失败 {tot_fail}, 耗时 {(time.time()-t0)/60:.1f}min", flush=True)

    # 合并分片到主库
    print("[合并] 写入 bars.db...", flush=True)
    con = sqlite3.connect(str(DB_PATH))
    con.executescript(SCHEMA)
    merged = 0
    for shard_id, _, _ in results:
        sf = SHARD_DIR / f"shard_{shard_id:02d}.db"
        if not sf.exists():
            continue
        sc = sqlite3.connect(str(sf))
        rows = sc.execute(
            "SELECT code,date,open,high,low,close,preclose,volume,amount,turn,pct_chg,is_st,adjust,source "
            "FROM daily_bar").fetchall()
        sc.close()
        con.executemany(
            "INSERT OR REPLACE INTO daily_bar "
            "(code,date,open,high,low,close,preclose,volume,amount,turn,pct_chg,is_st,adjust,source) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        merged += len(rows)
        sf.unlink()  # 清理分片
    con.commit()
    codes = con.execute("SELECT COUNT(DISTINCT code) FROM daily_bar").fetchone()[0]
    total = con.execute("SELECT COUNT(*) FROM daily_bar").fetchone()[0]
    dmin, dmax = con.execute("SELECT MIN(date),MAX(date) FROM daily_bar").fetchone()
    con.close()
    print(f"[完成] 本次合并 {merged} 行; 库累计 {codes} 只 / {total} 行 / {dmin}~{dmax}", flush=True)


if __name__ == "__main__":
    main()
