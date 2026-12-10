# -*- coding: utf-8 -*-
"""scripts/gen_portal_snapshot.py — 真实行情快照（手机门户 top 榜）

直接从本地 bars.db 计算，不经任何写死的股票清单：
    python scripts/gen_portal_snapshot.py                 # 默认 data/demo（LWQUANT_CACHE_DIR 优先）
    python scripts/gen_portal_snapshot.py --date 2026-12-09 --top 10

产物：output/portal_real_snapshot.json
    {"data_date","source","count","top_gainers":[{"code","close","chg20","chg60","vol_ratio"}]}

口径：
- chg20 / chg60 = 截至 data_date 的收盘价 / 20(60) 个交易日前收盘价 - 1（百分数，close-to-close）
- vol_ratio    = 最新一日成交量 / 前 20 个交易日均量（不含当日，>1 放量）
"""
import argparse
import json
import os
try:
    from data.db import ro_connect
except ModuleNotFoundError:      # 以脚本方式直接运行（python data/xxx.py / scripts/xxx.py）时补包根
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
    from data.db import ro_connect
import sqlite3
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent


def resolve_db() -> Path:
    """库路径：LWQUANT_CACHE_DIR/bars.db > data/demo/bars.db > data/cache/bars.db"""
    env = os.environ.get("LWQUANT_CACHE_DIR")
    cands = []
    if env:
        cands.append(Path(env) / "bars.db")
    cands += [BASE / "data" / "demo" / "bars.db", BASE / "data" / "cache" / "bars.db"]
    for p in cands:
        if p.exists():
            return p
    raise SystemExit(f"找不到 bars.db，尝试过：{[str(c) for c in cands]}")


def load_rows(db: Path, adjust: str, end: str | None):
    con = ro_connect(str(db), timeout=5)
    try:
        sql = ("SELECT code, date, close, volume FROM daily_bar "
               "WHERE adjust=? AND close>0")
        args = [adjust]
        if end:
            sql += " AND date<=?"
            args.append(end)
        sql += " ORDER BY code, date"
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def build(db: Path, data_date: str | None, top_n: int, adjust: str) -> dict:
    rows = load_rows(db, adjust, data_date)
    if not rows:
        raise SystemExit("daily_bar 无数据（检查 adjust/日期范围）")

    series: dict[str, dict] = {}
    for code, date, close, vol in rows:
        s = series.setdefault(code, {"dates": [], "close": [], "vol": []})
        s["dates"].append(str(date))
        s["close"].append(float(close))
        s["vol"].append(float(vol or 0))

    # 数据日 = 全库出现频次最高的最新交易日（防个别股票停牌导致日期漂移）
    all_dates = sorted({d for s in series.values() for d in s["dates"]})
    d_date = all_dates[-1]

    stocks = []
    for code, s in series.items():
        if s["dates"][-1] != d_date:      # 该股当日无行情（停牌/退市）→ 不计入
            continue
        c, v = s["close"], s["vol"]
        n = len(c)
        rec = {
            "code": code,
            "close": round(c[-1], 2),
            "chg20": round((c[-1] / c[-21] - 1) * 100, 2) if n >= 21 and c[-21] > 0 else None,
            "chg60": round((c[-1] / c[-61] - 1) * 100, 2) if n >= 61 and c[-61] > 0 else None,
        }
        prev20 = v[-21:-1]                 # 前 20 日（不含当日）
        avg = sum(prev20) / len(prev20) if len(prev20) == 20 else 0.0
        rec["vol_ratio"] = round(v[-1] / avg, 3) if avg > 0 else None
        stocks.append(rec)

    ranked = sorted([r for r in stocks if r["chg20"] is not None],
                    key=lambda r: r["chg20"], reverse=True)

    con = ro_connect(str(db), timeout=5)
    try:
        sources = [r[0] for r in con.execute(
            "SELECT DISTINCT source FROM daily_bar WHERE adjust=?", (adjust,)).fetchall()]
    finally:
        con.close()

    return {
        "data_date": d_date,
        "source": ",".join(sorted(s for s in sources if s)) or "unknown",
        "count": len(stocks),
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "adjust": adjust,
        "method": "chg20/chg60=close-to-close（t/t-20、t/t-60）；vol_ratio=最新量/前20日均量",
        "top_gainers": ranked[:top_n],
        "all_count_ranked": len(ranked),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None, help="截止日（默认取库内最新交易日）")
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--adjust", default="qfq")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    db = resolve_db()
    out = Path(args.out) if args.out else BASE / "output" / "portal_real_snapshot.json"
    payload = build(db, args.date, args.top, args.adjust)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"库: {db}")
    print(f"数据日: {payload['data_date']} · 股票数: {payload['count']} · 源: {payload['source']}")
    print(f"产出: {out}")
    print("\n涨幅前 3：")
    for r in payload["top_gainers"][:3]:
        print(f"  {r['code']}  close={r['close']}  chg20={r['chg20']:+.2f}%  "
              f"chg60={r['chg60']:+.2f}%  vol_ratio={r['vol_ratio']}")


if __name__ == "__main__":
    main()
