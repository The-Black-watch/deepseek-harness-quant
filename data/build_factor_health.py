# -*- coding: utf-8 -*-
"""★2026-12-10 #522 已升级为薄壳：旧版只算 6 因子，会以 mtime 最新覆盖
build_distill_factors.py 产出的 276 因子全量版（曾致因子页净化分类塌缩为 0/3/3）。

现在任何调用方（HARNESS 自主 agent / daily_pipeline / 手动）执行本脚本
都会跑 276 因子全量管线（66 本地 + Alpha101 9 + Alpha158 63 + GTJA191 147）。
旧 6 因子实现见 git 历史 / build_factor_health_legacy 参考（已移除）。
"""
import os, sys, subprocess

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NEW = os.path.join(BASE, "data", "build_distill_factors.py")

if __name__ == "__main__":
    print("[build_factor_health] 已升级 → 转发 276 因子全量管线 build_distill_factors.py")
    r = subprocess.run([sys.executable, "-X", "utf8", NEW], cwd=BASE)
    sys.exit(r.returncode)
