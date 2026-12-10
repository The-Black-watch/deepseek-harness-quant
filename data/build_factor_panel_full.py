# -*- coding: utf-8 -*-
"""★2026-12-10 #522 已升级为薄壳：本脚本旧版产出 66 因子版（含事件因子 ICIR 爆炸问题），
会被 build_distill_factors.py 的 276 因子全量版（66 本地 + Alpha101 9 + Alpha158 63 +
GTJA191 147，含爆炸保护与 Sumif 污染修复）覆盖口径。任何调用方执行本脚本
都会转发 276 因子全量管线。旧实现备份于 build_factor_panel_legacy_backup.py.bak。
"""
import os, sys, subprocess

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NEW = os.path.join(BASE, "data", "build_distill_factors.py")

if __name__ == "__main__":
    print("[build_factor_panel_full] 已升级 → 转发 276 因子全量管线 build_distill_factors.py")
    r = subprocess.run([sys.executable, "-X", "utf8", NEW], cwd=BASE)
    sys.exit(r.returncode)
