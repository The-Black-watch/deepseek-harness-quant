#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 fetch_fund.py 下载的 finance.db（JSON 财务摘要）同步成系统期望的格式：
1. data/cache/finance_ts.db · financials_ts —— PIT 财报（stock_check 成长维/pitch_replay/subject_stats 用）
   ann_date 用法定披露截止日（年报 04-30 / 一季报 04-30 / 中报 08-31 / 三季报 10-31），保守无前视
2. data/cache/finance.db · valuation —— 估值表（scan.load_valuation_local 用，点亮估值维）
   pe_ttm/pe/pb 由最新价 × 摘要 EPS/BPS 计算
"""
import sqlite3, json, time, os
from datetime import datetime, timedelta

SRC = "data/demo/finance.db"
BARS = "data/demo/bars.db"
TS_DB = "data/cache/finance_ts.db"
VAL_DB = "data/cache/finance.db"

def log(m): print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)

def fnum(v):
    try:
        f = float(v)
        return None if f != f else f  # NaN→None
    except Exception:
        return None

def ann_date(period):
    """PIT 披露日：期末 + 法定披露截止（保守）"""
    m = period[5:7]
    lag = {"12": 150, "03": 45, "06": 75, "09": 45}.get(m, 60)
    d = datetime.strptime(period, "%Y%m%d") + timedelta(days=lag)
    return d.strftime("%Y-%m-%d")

def main():
    t0 = time.time()
    src = sqlite3.connect(f"file:{SRC}?mode=ro", uri=True, timeout=120)
    rows = src.execute("SELECT code, data FROM fin").fetchall()
    src.close()
    log(f"读取 {len(rows)} 只股票财务摘要")

    # 最新价（估值用）
    bars = sqlite3.connect(f"file:{BARS}?mode=ro", uri=True, timeout=120)
    prices = dict(bars.execute(
        "SELECT code, close FROM daily_bar WHERE date=(SELECT MAX(date) FROM daily_bar)"))
    last_day = bars.execute("SELECT MAX(date) FROM daily_bar").fetchone()[0]
    bars.close()
    log(f"最新交易日 {last_day} · {len(prices)} 只价格")

    # ── 1. financials_ts ──
    os.makedirs("data/cache", exist_ok=True)
    if os.path.exists(TS_DB):
        os.remove(TS_DB)
    ts = sqlite3.connect(TS_DB, timeout=120)
    ts.execute("""CREATE TABLE financials_ts(
        code TEXT, end_date TEXT, ann_date TEXT, n_income REAL, total_hldr_eqy_exc_min_int REAL,
        revenue REAL, eps REAL, bps REAL, roe REAL, debt_ratio REAL,
        np_growth REAL, rev_growth REAL, PRIMARY KEY(code, end_date))""")
    n_ts = 0
    # ── 2. valuation ──
    if os.path.exists(VAL_DB):
        os.remove(VAL_DB)
    val = sqlite3.connect(VAL_DB, timeout=120)
    val.execute("""CREATE TABLE valuation(
        code TEXT, trade_date TEXT, pe REAL, pe_ttm REAL, pb REAL,
        dv_ratio REAL, dv_ttm REAL, total_mv REAL, circ_mv REAL,
        PRIMARY KEY(code, trade_date))""")
    n_val = n_pe_ok = 0
    for code, js in rows:
        try:
            d = json.loads(js)
            eps_s = d.get("每股指标", {}).get("基本每股收益", {})
            bps_s = d.get("每股指标", {}).get("每股净资产_最新股数", {})
            inc_s = d.get("常用指标", {}).get("归母净利润", {})
            eq_s = d.get("常用指标", {}).get("股东权益合计(净资产)", {})
            rev_s = d.get("常用指标", {}).get("营业总收入", {})
            roe_s = d.get("盈利能力", {}).get("净资产收益率(ROE)", {})
            debt_s = d.get("财务风险", {}).get("资产负债率", {})
            npg_s = d.get("成长能力", {}).get("归属母公司净利润增长率", {})
            rvg_s = d.get("成长能力", {}).get("营业总收入增长率", {})
            periods = sorted(set(inc_s) | set(eps_s) | set(eq_s))
            # financials_ts：全部报告期
            batch = []
            for p in periods:
                batch.append((code, f"{p[:4]}-{p[4:6]}-{p[6:]}", ann_date(p),
                              fnum(inc_s.get(p)), fnum(eq_s.get(p)), fnum(rev_s.get(p)),
                              fnum(eps_s.get(p)), fnum(bps_s.get(p)), fnum(roe_s.get(p)),
                              fnum(debt_s.get(p)), fnum(npg_s.get(p)), fnum(rvg_s.get(p))))
            if batch:
                ts.executemany("INSERT OR REPLACE INTO financials_ts VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", batch)
                n_ts += len(batch)
            # valuation：PE/PB
            px = prices.get(code)
            if px:
                def eps_ttm():
                    if not eps_s: return None
                    ps = sorted(eps_s)
                    latest = ps[-1]
                    e_cur = fnum(eps_s.get(latest))
                    if e_cur is None: return None
                    if latest.endswith("1231"):
                        return e_cur
                    prev_y = ps[-5] if len(ps) >= 5 else None  # 去年同期（季度序列近似）
                    # 找上一年同期与上年末
                    same_prev = None; prev_annual = None
                    for p in reversed(ps):
                        if p[4:] == latest[4:] and p[:4] < latest[:4]:
                            same_prev = fnum(eps_s.get(p)); break
                    for p in reversed(ps):
                        if p.endswith("1231") and int(p[:4]) < int(latest[:4]):
                            prev_annual = fnum(eps_s.get(p)); break
                    if prev_annual is not None and same_prev is not None:
                        return prev_annual + e_cur - same_prev
                    return e_cur
                e_ttm = eps_ttm()
                ps_ann = [p for p in sorted(eps_s or {}) if p.endswith("1231")]
                e_ann = fnum(eps_s.get(ps_ann[-1])) if ps_ann else None
                bps = fnum((bps_s or {}).get(sorted(bps_s)[-1])) if bps_s else None
                pe = round(px / e_ann, 2) if e_ann and e_ann > 0 else None
                pe_t = round(px / e_ttm, 2) if e_ttm and e_ttm > 0 else None
                pb = round(px / bps, 2) if bps and bps > 0 else None
                val.execute("INSERT OR REPLACE INTO valuation VALUES(?,?,?,?,?,?,?,?,?)",
                            (code, last_day, pe, pe_t, pb, None, None, None, None))
                n_val += 1
                if pe_t or pe: n_pe_ok += 1
        except Exception:
            continue
    ts.commit(); ts.close()
    val.commit(); val.close()
    log(f"financials_ts {n_ts} 行 · valuation {n_val} 行（PE/PB 可算 {n_pe_ok}）· {time.time()-t0:.0f}s")

if __name__ == "__main__":
    main()
