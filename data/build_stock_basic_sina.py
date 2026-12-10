# -*- coding: utf-8 -*-
"""data/build_stock_basic_sina.py — 用 akshare 新浪免费接口生成 stock_basic.db

原版 data/fetch_stock_basic.py 依赖 baostock（本环境 IP 被黑名单），
本脚本用 akshare 免费接口替代：
  - stock_zh_a_spot()      全市场快照（代码/名称）
  - stock_sector_spot()    新浪行业板块（板块→成分股代码）

输出：data/cache/stock_basic.db  表 stock_basic(code,name,industry,ipo_date,out_date,status)
代码格式统一为 600519.SH / 000001.SZ（与原系统 code[:6] 约定一致）
"""
import os
import sqlite3
import sys
import time
from pathlib import Path

for k in ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"]:
    os.environ.pop(k, None)

BASE = Path(__file__).resolve().parent.parent
CACHE = Path(os.environ.get("LWQUANT_CACHE_DIR", str(BASE / "data" / "cache")))
DB = CACHE / "stock_basic.db"


def norm(code: str) -> str:
    """sh600519 -> 600519.SH ; sz000001 -> 000001.SZ ; bj920000 -> 920000.BJ"""
    c = str(code).strip().lower()
    if c.startswith(("sh", "sz", "bj")) and len(c) > 2:
        return c[2:] + "." + c[:2].upper()
    if "." in c:
        num, suf = c.split(".", 1)
        return num + "." + suf.upper()
    # 纯数字：按代码段推断市场
    if c.startswith("6"):
        return c + ".SH"
    if c.startswith(("0", "3")):
        return c + ".SZ"
    if c.startswith(("4", "8", "9")):
        return c + ".BJ"
    return c


def main():
    import akshare as ak

    print("[1/3] 拉取全市场股票列表（新浪快照）...")
    t = time.time()
    df = ak.stock_zh_a_spot()
    print(f"      快照 {len(df)} 行，耗时 {time.time()-t:.1f}s")
    basic = {}
    for _, r in df.iterrows():
        code = norm(r["代码"])
        basic[code] = {"name": str(r.get("名称", "")), "industry": "", "ipo": "", "out": "", "status": "1"}
    print(f"      规范化后 {len(basic)} 只")

    print("[2/3] 拉取行业板块映射（新浪）...")
    try:
        sec = ak.stock_sector_spot()
        n_ind = 0
        for _, r in sec.iterrows():
            ind = str(r.get("板块", ""))
            codes = str(r.get("股票代码", ""))
            for c in codes.split(","):
                c = c.strip()
                if not c:
                    continue
                code = norm(c)
                if code in basic:
                    basic[code]["industry"] = ind
                    n_ind += 1
        print(f"      行业映射 {n_ind} 条")
    except Exception as e:
        print(f"      行业映射失败（不影响主流程）: {repr(e)[:100]}")

    print("[3/3] 写入 stock_basic.db ...")
    CACHE.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(DB))
    con.execute("""CREATE TABLE IF NOT EXISTS stock_basic (
        code TEXT PRIMARY KEY, name TEXT, industry TEXT,
        ipo_date TEXT, out_date TEXT, status TEXT)""")
    con.execute("DELETE FROM stock_basic")
    rows = [(c, d["name"], d["industry"], d["ipo"], d["out"], d["status"]) for c, d in basic.items()]
    con.executemany("INSERT OR REPLACE INTO stock_basic VALUES (?,?,?,?,?,?)", rows)
    con.commit()
    total = con.execute("SELECT COUNT(*) FROM stock_basic").fetchone()[0]
    with_ind = con.execute("SELECT COUNT(*) FROM stock_basic WHERE industry!=''").fetchone()[0]
    sample = [r[0] for r in con.execute("SELECT code FROM stock_basic LIMIT 5")]
    con.close()
    print(f"      完成: {total} 只, 其中有行业 {with_ind} 只")
    print(f"      样例: {sample}")
    print(f"✅ {DB}")


if __name__ == "__main__":
    main()
