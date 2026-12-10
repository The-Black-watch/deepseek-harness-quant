# -*- coding: utf-8 -*-
"""data/build_factor_corr.py — 因子相关性矩阵（本地自建）

因子页「相关性」Tab 原来读 `data/factorpool/output/factor_corr_*.json`，
那是**外部因子池管线**的产出，本仓库没有生成脚本 → 页面永久空白。
本脚本用本地行情自建：向量化算 20 个因子 → 横截面 Spearman 秩相关 → 写回同格式文件。

口径：
    · 日频横截面相关性，取**近 N 个交易日（默认 20）均值**（单日易受极端行情干扰）
    · 只用当日有行情的股票（≥200 只才计入），因子缺失值成对剔除
    · 输出 |corr| ≥ 0.6 的"高冗余对"清单，供人工/自动去冗余参考

用法：
    python data/build_factor_corr.py                      # 近 20 日
    python data/build_factor_corr.py --days 60            # 近 60 日
    python data/build_factor_corr.py --start 2025-01-01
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

from data.factor_panel_local import load_panels, compute_factors

# ★API/页面实际读取 data/factorpool/output/ui_data/（origin: live_api._UI_DATA_DIR）
OUT_DIR = BASE / "data" / "factorpool" / "output" / "ui_data"
MIN_N = 200


def build(start="2025-01-01", days=20):
    t0 = time.time()
    panels = load_panels(start=start, min_codes=MIN_N)
    F = compute_factors(panels)
    dates = [d for d in panels["close"].index[-days:]]
    names = sorted(F.keys())

    # 逐日横截面 → 相关矩阵，累加求均值
    acc = pd.DataFrame(0.0, index=names, columns=names)
    cnt = 0
    last_date = None
    for d in dates:
        cols = {}
        for name in names:
            df = F[name]
            if d not in df.index:
                continue
            s = df.loc[d].dropna()
            if len(s) >= MIN_N:
                cols[name] = s
        if len(cols) < 3:
            continue
        cs = pd.DataFrame(cols)
        if cs.shape[1] < 3:
            continue
        # Spearman = 秩变换后的 Pearson
        corr = cs.rank().corr(method="pearson")
        acc = acc.add(corr.reindex(index=names, columns=names).fillna(0.0), fill_value=0.0)
        cnt += 1
        last_date = d
    if cnt == 0:
        raise SystemExit("没有可用的横截面（行情数据不足）")

    mat = (acc / cnt).copy()
    for i in range(len(names)):        # 对角线固定 1（numpy 只读视图不能直接 fill）
        mat.iloc[i, i] = 1.0

    pairs = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            v = mat.loc[a, b]
            if pd.notna(v) and abs(v) >= 0.6:
                pairs.append({"a": a, "b": b, "corr": round(float(v), 3)})
    pairs.sort(key=lambda x: -abs(x["corr"]))

    out = {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "date": str(last_date)[:10] if last_date is not None else "",
        "period": f"近 {cnt} 个交易日",
        "method": "Spearman 秩相关 · 日频横截面均值",
        "source": "本地行情（data/build_factor_corr.py 自建）",
        "n_stocks": int((panels["close"].loc[last_date] > 0).sum()) if last_date is not None else 0,
        "factors": names,
        "matrix": [[None if pd.isna(v) else round(float(v), 4) for v in row] for row in mat.values],
        "high_pairs": pairs[:40],
        "n_high_pairs": len(pairs),
        "elapsed_s": round(time.time() - t0, 1),
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    dst = OUT_DIR / f"factor_corr_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    dst.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"=== 因子相关性 ===")
    print(f"  因子 {len(names)} 个 · 样本 {cnt} 个横截面 · 数据日 {out['date']}")
    print(f"  高冗余对(|corr|≥0.6) {len(pairs)} 个" + (f"：{pairs[0]['a']} × {pairs[0]['b']} = {pairs[0]['corr']}" if pairs else ""))
    print(f"  → {dst.relative_to(BASE)}  ({out['elapsed_s']}s)")
    return out


def main():
    ap = argparse.ArgumentParser(description="因子相关性矩阵（本地自建）")
    ap.add_argument("--start", default="2025-01-01")
    ap.add_argument("--days", type=int, default=20, help="取最近 N 个横截面求均值")
    a = ap.parse_args()
    build(a.start, a.days)
    return 0


if __name__ == "__main__":
    sys.exit(main())
