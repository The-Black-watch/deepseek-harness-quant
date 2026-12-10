# -*- coding: utf-8 -*-
"""从交割单回合分析选股行为：位置/趋势/仓位/行业/估值 多维交叉盈亏"""
import json, sqlite3, statistics, re
from collections import defaultdict

R = json.load(open('output/trade_review_20261211.json', encoding='utf-8'))
rounds = R['rounds']
print(f"回合数 {len(rounds)}  总盈亏 {R['total_pnl']:,.0f}\n")

con = sqlite3.connect('file:data/demo/bars.db?mode=ro', uri=True)
qb = sqlite3.connect('file:data/demo/stock_basic.db?mode=ro', uri=True)
ind_map = dict(qb.execute("SELECT code, industry FROM stock_basic").fetchall())
q = sqlite3.connect('file:data/cache/finance_quality.db?mode=ro', uri=True)

def bars(code):
    suf = 'SH' if code.startswith('6') else ('BJ' if code.startswith(('4', '8')) else 'SZ')
    rows = con.execute("SELECT date, close, volume FROM daily_bar WHERE code=? AND date<=? ORDER BY date DESC LIMIT 30",
                       (f"{code}.{suf}", )).fetchall()
    return rows

def ctx(code, entry):
    suf = 'SH' if code.startswith('6') else 'SZ'
    rows = con.execute("SELECT date, close, volume FROM daily_bar WHERE code=? AND date<=? ORDER BY date DESC LIMIT 260",
                       (f"{code}.{suf}", entry)).fetchall()
    if len(rows) < 15:
        return None
    closes = [r[1] for r in rows][::-1]
    last = closes[-1]
    # 买入日前10日涨幅
    run10 = (last / closes[-11] - 1) * 100 if closes[-11] else None
    # 250日（或全部）高低点位置：买入价处于近一年区间的百分位
    yr = closes[-250:] if len(closes) >= 250 else closes
    pos = (last - min(yr)) / (max(yr) - min(yr)) * 100 if max(yr) > min(yr) else None
    # 均线：MA20 / MA60
    ma20 = sum(closes[-20:]) / 20 if len(closes) >= 20 else None
    ma60 = sum(closes[-60:]) / 60 if len(closes) >= 60 else None
    above = ma20 is not None and last > ma20
    gold = ma20 is not None and ma60 is not None and ma20 > ma60
    # 买入日量比：当日量 / 前5日均量
    return dict(run10=run10, pos=pos, above20=above, gold=gold)

# 估值：entry 时最近 pub_date <= entry 的 PB/ROE
pb_cache = {}
def val(code, entry):
    key = code
    if key not in pb_cache:
        pb_cache[key] = q.execute("SELECT report_date, pb, roe_avg FROM quality WHERE code=? ORDER BY report_date",
                                  (f"{code}.{'SH' if code.startswith('6') else 'SZ'}",)).fetchall()
    rows = pb_cache[key]
    best = None
    for rd, pb, roe in rows:
        pub = q.execute("SELECT pub_date FROM quality WHERE code=? AND report_date=?",
                        (f"{code}.{'SH' if code.startswith('6') else 'SZ'}", rd)).fetchone()
    return None  # 慢，跳过逐条查询

# 直接取最近一期质量因子（近似；PB 另从估值库取）
def val_recent(code):
    suf = 'SH' if code.startswith('6') else 'SZ'
    row = q.execute("SELECT roe_avg, liability_to_asset, gp_margin FROM quality WHERE code=? ORDER BY period DESC LIMIT 1",
                    (f"{code}.{suf}",)).fetchone()
    if not row or row[0] is None:
        return None
    return row

ev = sqlite3.connect('file:data/cache/finance.db?mode=ro', uri=True)
ev_cols = [c[1] for c in ev.execute('PRAGMA table_info(valuation)').fetchall()] if ev.execute("SELECT name FROM sqlite_master WHERE name='valuation'").fetchone() else []
def pb_recent(code):
    if 'code' not in ev_cols:
        return None
    suf = 'SH' if code.startswith('6') else 'SZ'
    row = ev.execute("SELECT pb FROM valuation WHERE code=? ORDER BY trade_date DESC LIMIT 1", (f"{code}.{suf}",)).fetchone()
    return row[0] if row else None

def agg(name, groups):
    print(f"── {name}")
    for g, rs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        pnls = [r['pnl'] for r in rs]
        win = sum(1 for p in pnls if p > 0) / len(pnls) * 100
        tot = sum(pnls)
        print(f"  {g:<22} n={len(rs):<4} 胜率 {win:4.0f}%  合计 {tot:>+12,.0f}  均 {tot/len(rs):>+9,.0f}")

for r in rounds:
    c = ctx(r['code'], r['entry'])
    if c:
        r['run10x'] = c['run10']; r['pos'] = c['pos']; r['above20'] = c['above20']; r['gold'] = c['gold']
    r['industry'] = ind_map.get(r['code'], '其他') or '其他'
    v = val_recent(r['code'])
    r['pb'] = pb_recent(r['code']) if v is None else None
    r['roe'] = v[0] if v else None

# 1. 买入位置：前10日涨幅
g = defaultdict(list)
for r in rounds:
    v = r.get('run10x')
    if v is None: g['无数据'].append(r)
    elif v > 15: g('高') if False else g['追高(前10日>+15%)'].append(r)
    elif v > 5: g['半山腰(+5%~+15%)'].append(r)
    elif v > -5: g['横盘(-5%~+5%)'].append(r)
    else: g['回调中(前10日<-5%)'].append(r)
agg('买入位置（买入前10日涨幅）', g)

# 2. 年内区间位置
g2 = defaultdict(list)
for r in rounds:
    v = r.get('pos')
    if v is None: g2['无数据'].append(r)
    elif v > 80: g2['近1年高位(>80%)'].append(r)
    elif v > 50: g2['中高位(50~80%)'].append(r)
    elif v > 20: g2['中低位(20~50%)'].append(r)
    else: g2['近1年低位(<20%)'].append(r)
agg('年内位置（买价在近1年高低区间的百分位）', g2)

# 3. 均线趋势
g3 = defaultdict(list)
for r in rounds:
    if r.get('gold') is None: g3['无数据'].append(r)
    elif r['gold'] and r['above20']: g3['多头排列(MA20>MA60且价>MA20)'].append(r)
    elif r['gold']: g3['中期多头但破MA20'].append(r)
    elif r['above20']: g3['仅短期站上MA20'].append(r)
    else: g3['空头排列(价<MA20, MA20<MA60)'].append(r)
agg('趋势状态（买入日均线）', g3)

# 4. 单笔投入规模
g4 = defaultdict(list)
for r in rounds:
    inv = r.get('invest') or 0
    if inv >= 200000: g4['重仓 ≥20万'].append(r)
    elif inv >= 100000: g4['中仓 10~20万'].append(r)
    elif inv >= 50000: g4['标准仓 5~10万'].append(r)
    else: g4['轻仓 <5万'].append(r)
agg('仓位规模（单回合投入）', g4)

# 5. 持股天数
g5 = defaultdict(list)
for r in rounds:
    d = r.get('days') or 0
    if d <= 2: g5['日内~T+2'].append(r)
    elif d <= 7: g5['超短 3~7天'].append(r)
    elif d <= 20: g5['短线 8~20天'].append(r)
    else: g5['被动长拿 >20天'].append(r)
agg('持股时长', g5)

def seg(r):
    c, n = r['code'], r['name']
    if 'ETF' in n: return 'ETF基金'
    if c.startswith(('300', '301')): return '创业板'
    if c.startswith('68'): return '科创板'
    if c.startswith(('60', '000', '001', '002', '003')): return '主板'
    return '北交所/其他'

# 6. 板块分布
g6 = defaultdict(list)
for r in rounds:
    g6[seg(r)].append(r)
worst = sorted(g6.items(), key=lambda kv: sum(r['pnl'] for r in kv[1]))
print('── 板块分布')
for ind, rs in worst:
    pnls = [r['pnl'] for r in rs]
    win = sum(1 for p in pnls if p > 0) / len(pnls) * 100
    print(f"  {ind:<16} n={len(rs):<3} 胜率 {win:3.0f}%  合计 {sum(pnls):>+12,.0f}  均 {sum(pnls)/len(rs):>+9,.0f}")

# 6b. 龙虎榜常客 vs 普通
lhb_codes = set(x[0] for x in R.get('lhb_hits', []))
g6b = defaultdict(list)
for r in rounds:
    g6b['龙虎榜上榜股' if r['code'] in lhb_codes else '普通股'].append(r)
agg('是否龙虎榜游资票', g6b)

# 7. 高 PB 买入（贵）vs 低 PB
g7 = defaultdict(list)
for r in rounds:
    pb = r.get('pb')
    if pb is None: continue
    if pb > 5: g7['高估值 PB>5'].append(r)
    elif pb > 2: g7['中估值 PB 2~5'].append(r)
    else: g7['低估值 PB≤2'].append(r)
agg('买入估值（最新PB近似）', g7)

# 8. 赢家 vs 输家画像对比
wins = [r for r in rounds if r['pnl'] > 0]
loss = [r for r in rounds if r['pnl'] <= 0]
def med(rs, k):
    vals = [r[k] for r in rs if r.get(k) is not None]
    return statistics.median(vals) if vals else None
print('── 赢家 vs 输家画像')
print(f"  买入前10日涨幅中位数: 赢 {med(wins,'run10x')}%  vs  输 {med(loss,'run10x')}%")
print(f"  年内位置中位数: 赢 {med(wins,'pos')}  vs  输 {med(loss,'pos')}")
print(f"  持股天数中位数: 赢 {med(wins,'days')}  vs  输 {med(loss,'days')}")
print(f"  多头排列占比: 赢 {sum(1 for r in wins if r.get('gold'))/max(len(wins),1)*100:.0f}%  vs  输 {sum(1 for r in loss if r.get('gold'))/max(len(loss),1)*100:.0f}%")
print(f"  重仓≥20万占比: 赢 {sum(1 for r in wins if (r.get('invest') or 0)>=200000)/max(len(wins),1)*100:.0f}%  vs  输 {sum(1 for r in loss if (r.get('invest') or 0)>=200000)/max(len(loss),1)*100:.0f}%")

# 9. 重复操作股
cnt = defaultdict(list)
for r in rounds: cnt[(r['code'], r['name'])].append(r)
multi = {k: v for k, v in cnt.items() if len(v) >= 3}
print(f'── 反复操作的股票（≥3回合）：{len(multi)} 只')
for k, v in sorted(multi.items(), key=lambda kv: sum(r['pnl'] for r in kv[1]))[:8]:
    tot = sum(r['pnl'] for r in v)
    win = sum(1 for r in v if r['pnl'] > 0) / len(v) * 100
    print(f"  {k[1]} {k[0]}  {len(v)}回合  胜率{win:.0f}%  合计 {tot:>+,.0f}")

con.close(); qb.close(); q.close()
