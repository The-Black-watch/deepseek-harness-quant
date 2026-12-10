# -*- coding: utf-8 -*-
"""data/build_factor_ui_data.py — 因子页治理类数据块本地自建（4 个文件一次生成）

原来这 4 个文件由**外部因子池管线**产出（本仓库无生成脚本）→ 页面永久空白：
    · factor_usage_*.json          因子用途分层（EXT 决策 / 排雷 / 暂缓 / 禁用）
    · factor_alert_rules_*.json    分级预警（红禁用 / 橙降权 / 黄观察）
    · frc_mine_rules_*.json        FRC 排雷规则（减分制）
    · factor_style_rotation_*.json 风格轮动（当前风格 + boost/trim 因子 → **直接改扫描权重**）

本脚本按「本地可算」的口径重建，全部可溯源：
    · 因子状态/ICIR  ← data/factorpool/output/health/health_*.csv（因子池每日健康表，本地已有）
    · 风格轮动        ← 本地行情算「近 N 日各风格代表因子的 IC」，谁在赚钱就是当前风格
                         （风格 → boost/trim 因子清单来自下方 STYLE_DEFS，可配置化扩展）

用法：
    python data/build_factor_ui_data.py                 # 全部 4 个
    python data/build_factor_ui_data.py --only style    # 只算风格轮动
    python data/build_factor_ui_data.py --ic-days 40    # 风格判定用近 40 日 IC
"""
import argparse
import csv
import glob
import json
import sys
import time
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

OUT_DIR = BASE / "data" / "factorpool" / "output" / "ui_data"
HEALTH_DIR = BASE / "data" / "factorpool" / "output" / "health"

# 风格定义（★可扩展：新增风格/调整 boost-trim 只改这里）
STYLE_DEFS = {
    "动量": {
        "rep": ["mom_60", "ma_diff_50", "trend_slope_20"],
        "boost": ["mom_20", "mom_60", "mom_120", "ma_diff_50", "trend_slope_20", "rps_120"],
        "trim": ["reversal_5", "max_ret_20"],
    },
    "反转": {
        "rep": ["reversal_5"],
        "boost": ["reversal_5", "max_ret_20", "skew_20"],
        "trim": ["mom_20", "mom_60", "rps_120"],
    },
    "低波": {
        "rep": ["lowvol_60", "atr_20", "downside_vol_60"],
        "boost": ["lowvol_60", "atr_20", "downside_vol_60"],
        "trim": ["max_ret_20", "vol_ratio_20", "vol_std_20"],
    },
    "量能": {
        "rep": ["turn_20", "vol_ratio_20", "turn_std_20"],
        "boost": ["turn_20", "turn_std_20", "vol_ratio_20", "turn_mid_prox"],
        "trim": ["amihud_20"],
    },
}
BOOST_X, TRIM_X = 1.2, 0.8


# ------------------------------------------------------------------ 健康表
def load_health():
    """最新（行数最多）的 health CSV → [{factor,status,icir120,icir120_chg,ic_mean,category,desc}]"""
    files = sorted(glob.glob(str(HEALTH_DIR / "health_*.csv")),
                   key=lambda p: (sum(1 for _ in open(p, encoding="utf-8", errors="replace")),
                                  Path(p).stat().st_mtime))
    if not files:
        return []
    rows = []
    with open(files[-1], encoding="utf-8", errors="replace") as f:
        for r in csv.DictReader(f):
            def _f(k):
                try:
                    return float(r.get(k)) if r.get(k) not in (None, "", "nan") else None
                except Exception:
                    return None
            rows.append({
                "factor": (r.get("factor") or "").strip(),
                "status": (r.get("status") or "").strip(),
                "icir120": _f("icir120"),
                "icir120_chg": _f("icir120_chg"),
                "ic_mean": _f("ic_mean"),
                "category": (r.get("category") or "").strip(),
                "desc": (r.get("desc") or "").strip(),
                "test_date": (r.get("test_date") or "").strip(),
            })
    return rows


def _is(row, *keys):
    s = row["status"]
    return any(k in s for k in keys)


# ------------------------------------------------------------------ 1) 用途分层
def build_usage(rows):
    """因子用途分层：谁能进决策链、谁只用于排雷、谁暂缓/禁用"""
    layers = {"ext_decision": {}, "frc_mine": {}, "deferred": {}, "disabled": {}, "unknown": {}}
    for r in rows:
        f, s, ic = r["factor"], r["status"], r["icir120"]
        if _is(r, "失效", "数据不足", "噪声") or (ic is not None and abs(ic) < 0.1):
            layers["disabled"][f] = {"reason": s or "ICIR120 过低", "icir120": ic}
        elif _is(r, "反向"):
            # 反向有效 = 方向要反着用 → 只进排雷层，不进选股
            layers["frc_mine"][f] = {"reason": s, "icir120": ic}
        elif ic is not None and abs(ic) >= 0.5 and _is(r, "有效") and not _is(r, "弱"):
            layers["ext_decision"][f] = {"reason": s, "icir120": ic}
        elif ic is not None and abs(ic) >= 0.2:
            layers["deferred"][f] = {"reason": s or "弱有效", "icir120": ic}
        else:
            layers["unknown"][f] = {"reason": s or "-", "icir120": ic}
    out = {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": "本地因子健康表（data/build_factor_ui_data.py 自建）",
        "date": rows[0].get("test_date") if rows else "",
        "n_factors": len(rows),
        "layers": layers,
        "counts": {k: len(v) for k, v in layers.items()},
        "legend": {
            "ext_decision": "EXT 决策：ICIR120≥0.5 且状态有效 → 直接参与机会池打分",
            "frc_mine": "排雷：反向有效因子，只做减分/否决提示",
            "deferred": "暂缓：弱有效（0.2≤|ICIR120|<0.5），观察不主用",
            "disabled": "禁用：失效/数据不足/|ICIR120|<0.1，不进入决策链",
        },
    }
    return out


# ------------------------------------------------------------------ 2) 分级预警
def build_alerts(rows):
    alerts = []
    for r in rows:
        f, s, ic, chg = r["factor"], r["status"], r["icir120"], r["icir120_chg"]
        level = None
        if _is(r, "失效", "数据不足") or (ic is not None and ic < -0.3):
            level = "red"
        elif ic is not None and abs(ic) < 0.3:
            level = "orange"
        elif (chg is not None and chg < -0.1) or (r["ic_mean"] is not None and r["ic_mean"] < 0):
            level = "yellow"
        if level:
            alerts.append({"factor": f, "level": level, "icir120": ic,
                           "icir120_chg": chg, "ic_mean": r["ic_mean"],
                           "status": s, "category": r["category"]})
    order = {"red": 0, "orange": 1, "yellow": 2}
    alerts.sort(key=lambda a: (order[a["level"]], a["icir120"] if a["icir120"] is not None else 9))
    counts = {lv: sum(1 for a in alerts if a["level"] == lv) for lv in ("red", "orange", "yellow")}
    return {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": "本地因子健康表（data/build_factor_ui_data.py 自建）",
        "date": rows[0].get("test_date") if rows else "",
        "rules": {
            "red": "状态失效/数据不足，或 ICIR120 < -0.3 → 禁用（方向反/失效）",
            "orange": "|ICIR120| < 0.3 → 降权",
            "yellow": "60 日 IC 转负或 ICIR120 环比下滑 >0.1 → 观察",
        },
        "alerts": alerts[:300],
        "counts": counts,
        "n_total": len(alerts),
    }


# ------------------------------------------------------------------ 3) FRC 排雷规则
def build_frc(rows):
    """FRC：对反向/失效因子做减分（不硬剔除），与 scan 的 factor_eff 降权互补"""
    rules = []
    for r in rows:
        f, s, ic = r["factor"], r["status"], r["icir120"]
        if not (_is(r, "反向", "失效") or (ic is not None and ic < -0.1)):
            continue
        if ic is None:
            continue
        deduct = 0
        if _is(r, "失效"):
            deduct = 30
        elif abs(ic) >= 0.5:
            deduct = 20
        elif abs(ic) >= 0.3:
            deduct = 12
        else:
            deduct = 6
        stability = ("稳定" if _is(r, "稳定", "有效") else
                     "漂移" if _is(r, "漂移", "衰减") else "不稳")
        rules.append({
            "factor": f,
            "deduct": deduct,
            "ex60": f"ICIR120 {ic:+.2f}",
            "stability": stability,
            "status": s,
            "category": r["category"],
        })
    rules.sort(key=lambda x: -x["deduct"])
    return {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": "本地因子健康表（data/build_factor_ui_data.py 自建）",
        "date": rows[0].get("test_date") if rows else "",
        "trigger": "反向有效 / 失效 / ICIR120<-0.1",
        "iron_rule": "反向与失效因子一律不得用于选股；命中即按上表减分（减分制，不硬剔除，避免单点误杀）",
        "rules": rules[:120],
        "n_rules": len(rules),
    }


# ------------------------------------------------------------------ 4) 风格轮动
def build_style(ic_days=40, start="2025-06-01"):
    """当前风格 = 近 N 日「风格代表因子」的横截面 IC 最强的那一类"""
    import numpy as np
    import pandas as pd
    from data.factor_panel_local import load_panels, compute_factors

    panels = load_panels(start=start, min_codes=200)
    F = compute_factors(panels)
    close = panels["close"]
    fwd = close.shift(-1) / close - 1
    dates = list(close.index[-ic_days:])

    def ic_of(name):
        df = F.get(name)
        if df is None:
            return None
        ics = []
        for d in dates[:-1]:
            if d not in df.index:
                continue
            pair = pd.concat([df.loc[d], fwd.loc[d]], axis=1, keys=["f", "r"]).dropna()
            if len(pair) < 200:
                continue
            v = pair["f"].rank().corr(pair["r"].rank())
            if pd.notna(v):
                ics.append(float(v))
        return float(np.mean(ics)) if ics else None

    style_scores = {}
    rep_ic = {}
    for style, meta in STYLE_DEFS.items():
        vals = []
        for rep in meta["rep"]:
            v = ic_of(rep)
            if v is not None:
                vals.append(v)
                rep_ic[rep] = round(v, 4)
        style_scores[style] = round(float(np.mean(vals)), 4) if vals else None

    valid = {k: v for k, v in style_scores.items() if v is not None}
    cur = max(valid, key=valid.get) if valid else None
    weights = {k: {"boost": v["boost"], "trim": v["trim"], "boost_x": BOOST_X, "trim_x": TRIM_X}
               for k, v in STYLE_DEFS.items()}
    return {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "date": str(close.index[-1])[:10],
        "current_style": cur,
        "style_scores": style_scores,
        "rep_ic": rep_ic,
        "weights": weights,
        "method": f"近 {ic_days} 日风格代表因子横截面 IC（因子 vs 次日收益）取均值，最大者为当前风格",
        "source": "本地行情自建（data/build_factor_ui_data.py）",
        "note": "boost/trim 因子在机会池打分时 ×1.2 / ×0.8（scan._style_weights 直接消费）",
    }


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser(description="因子页治理数据块本地自建")
    ap.add_argument("--only", default="all", choices=["all", "usage", "alert", "frc", "style"])
    ap.add_argument("--ic-days", type=int, default=40)
    a = ap.parse_args()
    t0 = time.time()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    made = []

    if a.only in ("all", "usage", "alert", "frc"):
        rows = load_health()
        if not rows:
            print("⚠ 没有因子健康表（data/factorpool/output/health/health_*.csv）——先跑 data/build_distill_factors.py")
        else:
            print(f"健康表 {len(rows)} 个因子（{rows[0].get('test_date')}）")
            if a.only in ("all", "usage"):
                out = build_usage(rows)
                p = OUT_DIR / f"factor_usage_{ts}.json"
                p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
                made.append(("用途分层", out["counts"], p.name))
            if a.only in ("all", "alert"):
                out = build_alerts(rows)
                p = OUT_DIR / f"factor_alert_rules_{ts}.json"
                p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
                made.append(("分级预警", out["counts"], p.name))
            if a.only in ("all", "frc"):
                out = build_frc(rows)
                p = OUT_DIR / f"frc_mine_rules_{ts}.json"
                p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
                made.append(("FRC 排雷", {"rules": out["n_rules"]}, p.name))

    if a.only in ("all", "style"):
        try:
            out = build_style(a.ic_days)
            p = OUT_DIR / f"factor_style_rotation_{ts}.json"
            p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
            made.append(("风格轮动", {"当前": out["current_style"], "分数": out["style_scores"]}, p.name))
        except Exception as e:
            print(f"⚠ 风格轮动失败：{type(e).__name__}: {str(e)[:90]}")

    for name, info, fn in made:
        print(f"  ✅ {name}: {info} → ui_data/{fn}")
    print(f"完成 {len(made)} 个文件，用时 {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
