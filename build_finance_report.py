# -*- coding: utf-8 -*-
"""build_finance_report.py — fin(JSON 财务摘要) → finance.db:finance_report + valuation
补齐数据资产页「finance_report / valuation 读取失败」缺口：
- finance_report: 归母净利/营收/单季值/单季同比/eps/roe（自算单季=累计差分，同比=对去年同季）
- valuation: 从 data/cache/finance.db valuation（5225 只快照）整表复制
"""
import sqlite3, json, os

BASE = os.path.dirname(os.path.abspath(__file__))
FIN = os.path.join(BASE, 'data/demo/finance.db')
EV = os.path.join(BASE, 'data/cache/finance.db')


def periods_sorted(d):
    return sorted(d.keys())


def sq_value(cum_map, p):
    """累计值 → 单季值（差分）"""
    y, m = p[:4], p[4:6]
    prev = {'06': '0331', '09': '0630', '12': '0930'}.get(m)
    if m == '03':
        return cum_map.get(p)
    pv = cum_map.get(y + prev)
    cv = cum_map.get(p)
    if cv is None:
        return None
    if pv is None:
        return cv
    return cv - pv


def sq_yoy(cum_map, p):
    """单季同比 = 本单季 / 去年同单季 - 1"""
    y = int(p[:4]); m = p[4:6]
    def cum(yy):
        return cum_map.get(f'{yy}{m[0]}{m[1:]}'.replace(m[1:], m[1:]))
    cur_y, prev_y = p[:4], str(int(p[:4]) - 1)
    cur = sq_value(cum_map, p)
    prev = sq_value(cum_map, prev_y + p[4:])
    if cur is None or prev in (None, 0):
        return None
    return round((cur - prev) / abs(prev) * 100, 2)


def main():
    con = sqlite3.connect(FIN)
    con.execute("""CREATE TABLE IF NOT EXISTS finance_report (
        code TEXT, period TEXT, net_profit REAL, revenue REAL,
        sq_net_profit REAL, sq_net_yoy REAL, sq_revenue REAL, sq_rev_yoy REAL,
        eps REAL, roe REAL, source TEXT,
        PRIMARY KEY (code, period))""")
    rows = con.execute("SELECT code, data FROM fin").fetchall()
    out = []
    for code, data in rows:
        try:
            d = json.loads(data)
        except Exception:
            continue
        common = d.get('常用指标') or {}
        np_map = common.get('归母净利润') or {}
        rev_map = common.get('营业总收入') or {}
        eps_map = (d.get('每股指标') or {}).get('基本每股收益') or {}
        roe_map = (d.get('盈利能力') or {}).get('净资产收益率(ROE)') or common.get('净资产收益率(ROE)') or {}
        for p in periods_sorted(np_map):
            per = f"{p[:4]}-{p[4:6]}-{p[6:]}"
            out.append((code, per, np_map.get(p), rev_map.get(p),
                        sq_value(np_map, p), sq_yoy(np_map, p),
                        sq_value(rev_map, p), sq_yoy(rev_map, p),
                        eps_map.get(p), roe_map.get(p), 'ths_fin_abstract'))
    con.executemany("INSERT OR REPLACE INTO finance_report VALUES (?,?,?,?,?,?,?,?,?,?,?)", out)
    con.commit()
    n1 = con.execute("SELECT COUNT(*) FROM finance_report").fetchone()[0]
    n2 = con.execute("SELECT COUNT(DISTINCT code) FROM finance_report").fetchone()[0]
    print(f"finance_report: {n1} 行 / {n2} 只")
    con.close()

    # valuation 整表复制
    if os.path.exists(EV):
        src = sqlite3.connect(f'file:{EV}?mode=ro', uri=True)
        cols = [c[1] for c in src.execute('PRAGMA table_info(valuation)').fetchall()]
        data = src.execute('SELECT * FROM valuation').fetchall()
        src.close()
        con2 = sqlite3.connect(FIN)
        con2.execute("CREATE TABLE IF NOT EXISTS valuation ({})".format(
            ','.join(f'{c} {"TEXT" if c in ("code","trade_date") else "REAL"}' for c in cols)))
        con2.execute("DELETE FROM valuation")
        con2.executemany(f"INSERT OR REPLACE INTO valuation VALUES ({','.join(['?'] * len(cols))})", data)
        con2.commit()
        n3 = con2.execute("SELECT COUNT(*) FROM valuation").fetchone()[0]
        con2.close()
        print(f"valuation: {n3} 行（列 {cols}）")


if __name__ == '__main__':
    main()
