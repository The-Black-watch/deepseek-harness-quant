# -*- coding: utf-8 -*-
"""data/build_factor_lifecycle.py — 因子生命周期（本地自建 ICIR 序列）

因子页「生命周期」Tab 原来读 `data/factorpool/output/factor_lifecycle_*.json`（外部管线产出，
本仓库无生成脚本）→ 页面永久空白。本脚本用本地行情自建：

    ① 逐日算「因子横截面 vs 次日收益」的 Spearman 秩相关 = 日频 IC
    ② 每个自然月末，取**近 120 个交易日**的 IC 序列 → ICIR120 = mean(IC)/std(IC)
    ③ 近 3 个月 ICIR120 斜率判相位：up（↑ 变强）/ down（↓ 衰减）/ stable
    ④ 输出与外部管线同构的 factor_lifecycle_<ts>.json（页面直接可读）

口径与限制（必须知道）：
    · IC 用**次日收益**（T+1），不做前视；收益来自 qfq 收盘价
    · 单日横截面 <200 只不计（残缺日剔除）
    · ICIR 未年化（mean/std），与因子池 health CSV 的 icir120 口径一致
    · 生命周期要覆盖"至少 120 日 + 12 个月末"，行情不足 2 年时序列会短，脚本会如实标注

用法：
    python data/build_factor_lifecycle.py                     # 默认近 3 年
    python data/build_factor_lifecycle.py --start 2024-01-01
    python data/build_factor_lifecycle.py --window 120 --months 12
"""
import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import numpy as np
import pandas as pd

from data.factor_panel_local import load_panels, compute_factors, month_ends

# ★API/页面实际读取 data/factorpool/output/ui_data/（origin: live_api._UI_DATA_DIR）
OUT_DIR = BASE / "data" / "factorpool" / "output" / "ui_data"
MIN_N = 200


def nightly_ic(panels, factors, names):
    """日频 IC：{factor: Series(date → IC)}（因子 vs 次日收益，横截面 Spearman）"""
    close = panels["close"]
    fwd = close.shift(-1) / close - 1          # 次日收益（T+1，无前视）
    out = {}
    for name in names:
        df = factors[name]
        ics = {}
        for d in close.index[:-1]:
            if d not in df.index:
                continue
            x = df.loc[d]
            y = fwd.loc[d]
            pair = pd.concat([x, y], axis=1, keys=["f", "r"]).dropna()
            if len(pair) < MIN_N:
                continue
            r = pair["f"].rank().corr(pair["r"].rank())
            if pd.notna(r):
                ics[d] = float(r)
        out[name] = pd.Series(ics).sort_index()
    return out


def build(start="2024-01-01", window=120, months=12):
    t0 = time.time()
    panels = load_panels(start=start, min_codes=MIN_N)
    factors = compute_factors(panels)
    names = sorted(factors.keys())
    print(f"[1/3] 面板 {panels['close'].shape[0]} 日 × {panels['close'].shape[1]} 只；因子 {len(names)} 个")

    ic = nightly_ic(panels, factors, names)
    print(f"[2/3] 日频 IC 算完（{time.time() - t0:.0f}s）")

    mes = month_ends(panels["close"].index)[-(months + 2):]
    out_factors = {}
    for name in names:
        s = ic[name]
        if len(s) < 10:
            continue
        series = []
        for d in mes:
            hist = s[s.index <= d].tail(window)
            if len(hist) < max(40, window // 3):
                continue
            mean_ic, std_ic = float(hist.mean()), float(hist.std(ddof=1)) if len(hist) > 2 else np.nan
            icir = (mean_ic / std_ic) if std_ic and not np.isnan(std_ic) and std_ic > 1e-12 else None
            series.append({
                "date": str(d)[:10],
                "icir120": round(icir, 4) if icir is not None else None,
                "ic_mean": round(mean_ic, 5),
                "ic_std": round(std_ic, 5) if std_ic == std_ic else None,
                "n_days": int(len(hist)),
            })
        if not series:
            continue
        vals = [x["icir120"] for x in series if x["icir120"] is not None]
        slope = (vals[-1] - vals[-3]) if len(vals) >= 3 else None
        phase = "stable" if slope is None else ("up" if slope > 0.05 else ("down" if slope < -0.05 else "stable"))
        out_factors[name] = {
            "series": series,
            # ★页面字段契约：factors.html 读 v.latest（数值）显示"最新"，
            #   latest_icir120 是本脚本的语义命名（两者同步，避免页面显示 —）
            "latest": vals[-1] if vals else None,
            "latest_icir120": vals[-1] if vals else None,
            "slope_3m": round(slope, 4) if slope is not None else None,
            "phase": phase,
            "n_samples": len(series),
            "ic_last_mean": series[-1]["ic_mean"],
        }

    phases = {"up": 0, "down": 0, "stable": 0}
    for v in out_factors.values():
        phases[v["phase"]] = phases.get(v["phase"], 0) + 1

    out = {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "date": str(panels["close"].index[-1])[:10],
        "method": "月频 ICIR120 序列（日频 IC 滚动 12 个月，mean/std）· 近 3 月斜率判相位",
        "source": "本地行情（data/build_factor_lifecycle.py 自建）",
        "window_days": window,
        "n_months": len(mes),
        "factors": out_factors,
        "summary": {"total": len(out_factors), **phases},
        "caveat": ("行情覆盖不足 2 年时序列偏短，相位判断仅供参考"
                   if len(panels["close"]) < 480 else ""),
        "elapsed_s": round(time.time() - t0, 1),
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    dst = OUT_DIR / f"factor_lifecycle_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    dst.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"[3/3] 因子 {len(out_factors)} 个 · 月末点 {len(mes)} · "
          f"相位 up {phases.get('up', 0)} / down {phases.get('down', 0)} / stable {phases.get('stable', 0)}")
    top = sorted(((v.get("latest_icir120") or 0, k) for k, v in out_factors.items()), reverse=True)[:5]
    if top:
        print("  ICIR120 最强：" + "，".join(f"{k}={v:.2f}" for v, k in top))
    dec = sorted(((v.get("slope_3m") or 0, k) for k, v in out_factors.items()))[:3]
    if dec:
        print("  衰减最快：" + "，".join(f"{k}({v:+.2f})" for v, k in dec))
    print(f"  → {dst.relative_to(BASE)}  ({out['elapsed_s']}s)")
    return out


def main():
    ap = argparse.ArgumentParser(description="因子生命周期（本地自建 ICIR 序列）")
    ap.add_argument("--start", default="2024-01-01")
    ap.add_argument("--window", type=int, default=120, help="ICIR 滚动窗口（交易日）")
    ap.add_argument("--months", type=int, default=12, help="输出最近 N 个月末采样")
    a = ap.parse_args()
    build(a.start, a.window, a.months)
    return 0


if __name__ == "__main__":
    sys.exit(main())
