# -*- coding: utf-8 -*-
"""validation/audit_payload_richness.py — 接口"数据充盈度"与数据新鲜度审计

背景：大量接口在数据缺失时返回 200 + 空结构（deck/live_api.py 有 100+ 处
      `except: pass`），页面于是渲染成一片 "—"，看起来像页面坏了。
      本脚本量化「200 但空」的程度，并检查数据日期是否过期。

指标：
    leaves      叶子节点数（标量值）
    filled      有意义的叶子（非 null / 非空串 / 非 "—" / 非 [] / {}）
    fill%       充盈度 = filled / leaves
    asof        载荷内出现的最新日期（YYYY-MM-DD 取最大）
    staleness   距今天数（>3 天标 ⚠，>14 天标 ✗）

用法：python validation/audit_payload_richness.py [--base URL] [--json out.json]
"""
import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from datetime import date, datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

APIS = [
    "/api/pool", "/api/pitch_v2", "/api/pitch_track", "/api/portfolio", "/api/timing",
    "/api/etf_map", "/api/tech_pitch", "/api/decisions", "/api/regime", "/api/subj_quant",
    "/api/pitch_track_pools", "/api/daily_report", "/api/market_kb", "/api/system_live",
    "/api/live/forward", "/api/live/factors", "/api/live/audit", "/api/live/pools",
    "/api/live/ranks", "/api/live/pool", "/api/live/opp", "/api/live/watch",
    "/api/live/holdings", "/api/live/tech", "/api/live/chain", "/api/live/review",
    "/api/live/alerts", "/api/live/funnel", "/api/live/actions", "/api/live/brief",
    "/api/live/calendar", "/api/live/validation", "/api/live/strong_hits",
    "/api/live/timing_dash", "/api/live/factor_dash", "/api/live/portal_dash",
    "/api/live/factor_perf", "/api/live/enums", "/api/live/data_assets",
    "/api/live/factor_ranking", "/api/live/db_view", "/api/live/factor_ui_pack",
    "/api/live/rotation_calendar", "/api/live/auction", "/api/live/realtime",
    "/api/live/turnlow_top", "/api/live/wufu_rotation",
]

EMPTY_STR = {"", "—", "-", "None", "null", "nan", "NaN", "0", "0.0"}
DATE_RE = re.compile(r"(20\d{2})[-/](\d{1,2})[-/](\d{1,2})")


def walk(obj, acc, dates, key=None):
    if isinstance(obj, dict):
        if not obj:
            acc["leaves"] += 1
            return
        for k, v in obj.items():
            walk(v, acc, dates, k)
    elif isinstance(obj, list):
        if not obj:
            acc["leaves"] += 1
            return
        for it in obj[:200]:
            walk(it, acc, dates, key)
    else:
        acc["leaves"] += 1
        if obj is None or (isinstance(obj, str) and obj.strip() in EMPTY_STR):
            acc["nulls"] += 1
        else:
            acc["filled"] += 1
        if isinstance(obj, str):
            for m in DATE_RE.finditer(obj):
                try:
                    dates.append(date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
                except ValueError:
                    pass


def fetch(url, timeout=30):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "richness"}), timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace")), None
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code}"
    except Exception as e:
        return None, str(e)[:80]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8787")
    ap.add_argument("--json", default="")
    a = ap.parse_args()
    today = date.today()
    rows = []
    print(f"== 接口充盈度 / 数据新鲜度（今天 {today}）==")
    print(f"{'接口':34s} {'叶子':>6} {'空值':>5} {'充盈%':>7} {'数据日':>11} {'天数':>5}")
    for p in APIS:
        obj, err = fetch(a.base.rstrip("/") + p)
        if err:
            rows.append({"api": p, "error": err})
            print(f"{p:34s} {'—':>6} {'—':>5} {'—':>7} {'不可用':>11} {'—':>5}   {err}")
            continue
        acc = {"leaves": 0, "filled": 0, "nulls": 0}
        dates = []
        walk(obj, acc, dates)
        fill = 100.0 * acc["filled"] / acc["leaves"] if acc["leaves"] else 0.0
        asof = max(dates) if dates else None
        days = (today - asof).days if asof else None
        flag = ""
        if fill < 20:
            flag += " ⚠空壳"
        if days is not None and days > 14:
            flag += " ✗陈旧"
        elif days is not None and days > 3:
            flag += " ⚠偏旧"
        print(f"{p:34s} {acc['leaves']:>6} {acc['nulls']:>5} {fill:>6.1f}% "
              f"{str(asof or '—'):>11} {str(days if days is not None else '—'):>5}{flag}")
        rows.append({"api": p, "leaves": acc["leaves"], "nulls": acc["nulls"],
                     "fill_pct": round(fill, 1), "asof": str(asof) if asof else None,
                     "stale_days": days})

    ok = [r for r in rows if "error" not in r]
    shell = [r for r in ok if r["fill_pct"] < 20]
    old = [r for r in ok if r.get("stale_days") is not None and r["stale_days"] > 14]
    print(f"\n可用 {len(ok)}/{len(rows)} 个接口；空壳(<20%充盈) {len(shell)} 个；"
          f"数据超 14 天 {len(old)} 个")
    if shell:
        print("  空壳: " + ", ".join(r["api"] for r in shell))
    if old:
        print("  陈旧: " + ", ".join(f"{r['api']}({r['stale_days']}天)" for r in old))
    if a.json:
        Path(a.json).write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"明细写入 {a.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
