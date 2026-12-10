# -*- coding: utf-8 -*-
"""validation/smoke_test_import.py — 全模块 import 冒烟（隔离子进程 + 超时）

每个 .py 模块在独立子进程中 import（模块名由路径推导），记录：
    OK / IMPORT-ERROR / TIMEOUT
有副作用的脚本（__main__ 保护）import 时不会跑业务，安全。

用法：python validation/smoke_test_import.py [--timeout 60] [--json out.json]
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SKIP_DIRS = {"harness", "__pycache__", "build", "dist", "archive_old", "node_modules"}


def modname(p: Path) -> str:
    rel = p.relative_to(BASE).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--timeout", type=float, default=90)
    ap.add_argument("--json", default="")
    a = ap.parse_args()

    files = [p for p in BASE.rglob("*.py")
             if not (set(p.relative_to(BASE).parts) & SKIP_DIRS)]
    files.sort()
    env = dict(os.environ)
    env["LWQUANT_CACHE_DIR"] = str(BASE / "data" / "demo")
    env["PYTHONIOENCODING"] = "utf-8"
    env["MPLCONFIGDIR"] = "/tmp/mplcache"
    py = sys.executable

    results = []
    print(f"== 模块 import 冒烟 {len(files)} 个 ==")
    for i, p in enumerate(files, 1):
        m = modname(p)
        code = (
            "import importlib,sys,warnings;warnings.filterwarnings('ignore');"
            f"importlib.import_module({m!r});print('OK')"
        )
        try:
            r = subprocess.run([py, "-X", "utf8", "-c", code], cwd=str(BASE), env=env,
                               capture_output=True, text=True, timeout=a.timeout,
                               encoding="utf-8", errors="replace")
            ok = r.returncode == 0
            err = "" if ok else (r.stderr or r.stdout or "").strip().splitlines()[-1][:220]
        except subprocess.TimeoutExpired:
            ok, err = False, f"TIMEOUT >{a.timeout}s"
        results.append({"file": str(p.relative_to(BASE)), "module": m, "ok": ok, "err": err})
        print(f"[{'OK ' if ok else 'FAIL'}] {i}/{len(files)} {m}" + (f"  ← {err}" if err else ""),
              flush=True)

    bad = [r for r in results if not r["ok"]]
    print(f"\nimport 结果：{len(results)} 个模块，失败 {len(bad)}")
    for r in bad:
        print(f"  ✗ {r['module']}  ({r['file']})\n      {r['err']}")
    if a.json:
        Path(a.json).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
