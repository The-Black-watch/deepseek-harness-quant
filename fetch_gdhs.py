# -*- coding: utf-8 -*-
"""fetch_gdhs.py — 多进程拉取全市场股东户数历史 → data/demo/gdhs_full.db

数据源：东财 datacenter（stock_zh_a_gdhs_detail_em，单股全历史）
输出表：gdhs(code, date, num, chg_pct, ann_date)  code 为后缀式
用法：python3 fetch_gdhs.py            # 全量（断点续传：已有股票跳过）
"""
import sqlite3, json, time, sys, socket
from multiprocessing import Pool

socket.setdefaulttimeout(20)
DB = "data/demo/gdhs_full.db"
PROCS = 8


def init_db():
    con = sqlite3.connect(DB)
    con.execute("""CREATE TABLE IF NOT EXISTS gdhs (
        code TEXT, date TEXT, num REAL, chg_pct REAL, ann_date TEXT,
        PRIMARY KEY (code, date))""")
    con.commit()
    con.close()


def done_codes():
    con = sqlite3.connect(DB)
    s = {r[0] for r in con.execute("SELECT DISTINCT code FROM gdhs").fetchall()}
    con.close()
    return s


def all_codes():
    con = sqlite3.connect("data/demo/stock_basic.db")
    rows = con.execute("SELECT code FROM stock_basic").fetchall()
    con.close()
    return [r[0] for r in rows if not r[0].endswith(".BJ")]


def fetch_one(code):
    """单股：000711.SZ → 000711 东财接口 → 写库。返回 code 或 None(失败)。"""
    sym = code.split(".")[0]
    try:
        import akshare as ak
        df = ak.stock_zh_a_gdhs_detail_em(symbol=sym)
        if df is None or df.empty:
            return code  # 无数据也算"完成"（新股/长期无记录）
        cols = {"股东户数统计截止日": "date", "股东户数-本次": "num",
                "股东户数-增减比例": "chg_pct"}
        df = df.rename(columns=cols)
        rows = []
        for _, r in df.iterrows():
            d = str(r.get("date", ""))[:10]
            if not d:
                continue
            num = r.get("num")
            chg = r.get("chg_pct")
            # 东财 chg_pct 可能是 "3.25%" 字符串或小数
            try:
                chg = float(str(chg).replace("%", "")) if chg not in (None, "--") else None
            except Exception:
                chg = None
            try:
                num = float(num) if num not in (None, "--") else None
            except Exception:
                num = None
            rows.append((code, d, num, chg, d))
        if rows:
            con = sqlite3.connect(DB, timeout=30)
            con.executemany("INSERT OR REPLACE INTO gdhs VALUES (?,?,?,?,?)", rows)
            con.commit()
            con.close()
        return code
    except Exception as e:
        with open("output/fetch_gdhs_failed.jsonl", "a") as f:
            f.write(json.dumps({"code": code, "err": str(e)[:100]}, ensure_ascii=False) + "\n")
        return None


def main():
    init_db()
    todo = [c for c in all_codes() if c not in done_codes()]
    print(f"总 {len(all_codes())}, 已完成 {len(done_codes())}, 待拉 {len(todo)}")
    t0 = time.time()
    ok = fail = 0
    with Pool(PROCS) as pool:
        for i, r in enumerate(pool.imap_unordered(fetch_one, todo, chunksize=20)):
            if r:
                ok += 1
            else:
                fail += 1
            if (i + 1) % 200 == 0:
                el = time.time() - t0
                print(f"[{i+1}/{len(todo)}] ok={ok} fail={fail} {el:.0f}s 速率 {i/el:.1f}/s")
    print(f"完成: ok={ok} fail={fail} 用时 {time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()
