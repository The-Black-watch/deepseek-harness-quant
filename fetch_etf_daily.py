# -*- coding: utf-8 -*-
"""fetch_etf_daily.py — 补下载交割单涉及的 ETF/LOF 日线 → bars.db

数据源：新浪 fund_etf_hist_sina（东财 502 封禁）
用途：交割单选股画像的 ETF 回合需要买入日前行情
"""
import sqlite3, time, socket, sys
import akshare as ak

socket.setdefaulttimeout(20)
DB = "data/demo/bars.db"

ETFS = {
    "sh513310": "513310.SH", "sh588170": "588170.SH", "sh520500": "520500.SH",
    "sh501018": "501018.SH", "sh588200": "588200.SH", "sh512690": "512690.SH",
}


def main():
    con = sqlite3.connect(DB, timeout=30)
    ok = fail = 0
    for sym, code in ETFS.items():
        try:
            df = ak.fund_etf_hist_sina(symbol=sym)
            rows = [(code, r["date"], r["open"], r["high"], r["low"], r["close"],
                     None, r["volume"], r.get("amount") or 0, None, None, 0)
                    for _, r in df.iterrows()]
            con.executemany(
                "INSERT OR REPLACE INTO daily_bar(code,date,open,high,low,close,preclose,"
                "volume,amount,turn,pct_chg,is_st,adjust,source) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'none','sina_etf')", rows)
            con.commit()
            print(f"{code}: {len(rows)} 行")
            ok += 1
        except Exception as e:
            print(f"{code}: FAIL {str(e)[:60]}")
            fail += 1
        time.sleep(1)
    con.close()
    print(f"完成 ok={ok} fail={fail}")


if __name__ == "__main__":
    main()
