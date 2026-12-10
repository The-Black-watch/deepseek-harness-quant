#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 finance.db（JSON 财务摘要）灌 data/cache/finance_quality.db · quality 表
口径：比率制（0-1），与 fetch_quality.py 既有 schema 完全一致
- roe_avg ← 净资产收益率_平均 / 100
- gp_margin ← 毛利率 / 100；np_margin ← 销售净利率 / 100
- current_ratio ← 流动比率；liability_to_asset ← 资产负债率 / 100
- cfo_to_np ← 经营活动净现金/归属母公司的净利润；cfo_to_or ← 经营性现金净流量/营业总收入
period 取最近 8 个报告期；pub_date 用法定披露截止日（保守 PIT）
"""
import sqlite3, json, time, os
from datetime import datetime, timedelta

SRC = "data/demo/finance.db"
QDB = "data/cache/finance_quality.db"

def fnum(v):
    try:
        f = float(v)
        return None if f != f else f
    except Exception:
        return None

def ann_date(period):
    lag = {"12": 150, "03": 45, "06": 75, "09": 45}.get(period[5:7], 60)
    return (datetime.strptime(period, "%Y%m%d") + timedelta(days=lag)).strftime("%Y-%m-%d")

def main():
    t0 = time.time()
    src = sqlite3.connect(f"file:{SRC}?mode=ro", uri=True, timeout=120)
    rows = src.execute("SELECT code, data FROM fin").fetchall()
    src.close()
    q = sqlite3.connect(QDB, timeout=120)
    q.execute("""CREATE TABLE IF NOT EXISTS quality (
        code TEXT, period TEXT, roe_avg REAL, gp_margin REAL, np_margin REAL,
        current_ratio REAL, liability_to_asset REAL, cfo_to_np REAL, cfo_to_or REAL,
        pub_date TEXT, PRIMARY KEY(code, period))""")
    n = 0
    for code, js in rows:
        try:
            d = json.loads(js)
            roe_s = d.get("盈利能力", {}).get("净资产收益率_平均", {})
            gp_s = d.get("盈利能力", {}).get("毛利率", {})
            npm_s = d.get("盈利能力", {}).get("销售净利率", {})
            cr_s = d.get("财务风险", {}).get("流动比率", {})
            liab_s = d.get("财务风险", {}).get("资产负债率", {})
            cnp_s = d.get("收益质量", {}).get("经营活动净现金/归属母公司的净利润", {})
            cor_s = d.get("收益质量", {}).get("经营性现金净流量/营业总收入", {})
            periods = sorted(set(roe_s) | set(gp_s) | set(liab_s))[-8:]
            recs = []
            for p in periods:
                roe, gp, liab = fnum(roe_s.get(p)), fnum(gp_s.get(p)), fnum(liab_s.get(p))
                recs.append((code, f"{p[:4]}-{p[4:6]}-{p[6:]}",
                             roe / 100 if roe is not None else None,
                             gp / 100 if gp is not None else None,
                             fnum(npm_s.get(p)) / 100 if fnum(npm_s.get(p)) is not None else None,
                             fnum(cr_s.get(p)),
                             liab / 100 if liab is not None else None,
                             fnum(cnp_s.get(p)), fnum(cor_s.get(p)), ann_date(p)))
            if recs:
                q.executemany("INSERT OR REPLACE INTO quality VALUES(?,?,?,?,?,?,?,?,?,?)", recs)
                n += len(recs)
        except Exception:
            continue
    q.commit()
    log = f"quality {n} 行 · {time.time()-t0:.0f}s"
    print(f"[{time.strftime('%H:%M:%S')}] {log}")
    q.close()

if __name__ == "__main__":
    main()
