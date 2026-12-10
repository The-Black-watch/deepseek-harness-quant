# -*- coding: utf-8 -*-
"""validation/audit_field_contract.py — 前后端字段契约对拍（API 驱动渲染的关键防线）

原理：
  1) 真调每个 API，递归收集响应里出现过的**所有键名**（含数组元素内部）
  2) 解析页面 JS：定位 `LW.api.get('<url>').then(function (X) { … })` 的 then 体，
     抓出 `X.foo` / `X['foo']` 引用
  3) 引用过但响应里从未出现的键 → 契约缺口（页面上会渲染成 — / undefined / 0）

用法：
    python validation/audit_field_contract.py [--base URL] [--json out.json]
退出码：发现缺口返回 1（可接 CI）
"""
import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
PAGE_DIRS = [BASE / "ui_v2" / "pages", BASE / "ui_v2" / "components", BASE / "ui_v2" / "core"]


def keys_of(obj, out=None, depth=0):
    """递归收集所有键名"""
    if out is None:
        out = set()
    if depth > 8:
        return out
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.add(k)
            keys_of(v, out, depth + 1)
    elif isinstance(obj, list):
        for it in obj[:50]:
            keys_of(it, out, depth + 1)
    return out


def fetch(url, timeout=30):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "contract-audit"}),
                                    timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        return {"__http_error__": e.code}
    except Exception as e:
        return {"__error__": str(e)[:120]}


def then_bodies(src, var_names):
    """抓 LW.api.get(...).then(function (X) { BODY }) 的 BODY（按花括号配对）"""
    out = []
    for m in re.finditer(r"\.then\s*\(\s*function\s*\(\s*(\w+)\s*\)\s*\{", src):
        var = m.group(1)
        i = m.end() - 1
        depth = 0
        for j in range(i, min(len(src), i + 20000)):
            if src[j] == "{":
                depth += 1
            elif src[j] == "}":
                depth -= 1
                if depth == 0:
                    out.append((var, src[i:j + 1]))
                    break
    return out


CALL_RE = re.compile(r"""LW\.api\.(?:get|post)\(\s*['"]([^'"?]+)(\?[^'"]*)?['"]""")
FIELD_RE = lambda v: re.compile(rf"""\b{re.escape(v)}\s*(?:\.\s*([A-Za-z_$][\w$]*)|\[\s*['"]([^'"]+)['"]\s*\])""")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8787")
    ap.add_argument("--json", default="")
    a = ap.parse_args()

    files = []
    for d in PAGE_DIRS:
        files += sorted(d.glob("*.html")) + sorted(d.glob("*.js"))

    # API → 引用它的 (文件, 字段集合)
    refs = {}
    for f in files:
        src = f.read_text(encoding="utf-8", errors="replace")
        calls = list(CALL_RE.finditer(src))
        if not calls:
            continue
        bodies = then_bodies(src, None)
        for c in calls:
            api = c.group(1).rstrip("/")
            # 找本次调用之后最近的一个 then body
            nxt = src.find(".then", c.end())
            if nxt < 0:
                continue
            tail = src[nxt:nxt + 20000]
            ms = re.match(r"\.then\s*\(\s*function\s*\(\s*(\w+)\s*\)\s*\{", tail)
            if not ms:
                continue
            var = ms.group(1)
            i = nxt + ms.end() - 1
            depth = 0
            body = ""
            for j in range(i, min(len(src), i + 20000)):
                if src[j] == "{":
                    depth += 1
                elif src[j] == "}":
                    depth -= 1
                    if depth == 0:
                        body = src[i:j + 1]
                        break
            fields = set()
            for fm in FIELD_RE(var).finditer(body):
                fields.add(fm.group(1) or fm.group(2))
            if fields:
                refs.setdefault(api, []).append((f.name, fields))

    print(f"== 字段契约对拍：{len(refs)} 个 API 被页面消费 ==")
    report = []
    total_gap = 0
    for api, uses in sorted(refs.items()):
        if api.startswith("/api/proxy"):
            continue
        payload = fetch(a.base.rstrip("/") + api)
        if "__error__" in payload or "__http_error__" in payload:
            report.append({"api": api, "status": payload, "note": "接口不可用，跳过"})
            print(f"\n⚠ {api} 不可用：{str(payload)[:80]}")
            continue
        keys = keys_of(payload)
        all_fields = set()
        for _, fs in uses:
            all_fields |= fs
        # 页面自身状态键（不是 API 字段）：由 var 名自我赋值的常见模式豁免
        # 数组/内置方法名不是载荷字段（如 Promise.all 的 rs.forEach/map），跳过
        JS_BUILTIN = {"forEach", "map", "filter", "length", "concat", "join", "some", "every",
                      "reduce", "indexOf", "find", "slice", "push", "sort", "keys", "values",
                      "entries", "then", "catch", "push", "toString", "hasOwnProperty"}
        gaps = sorted(x for x in all_fields
                      if x not in keys and not x.startswith("_") and x not in JS_BUILTIN)
        total_gap += len(gaps)
        print(f"\n{'✅' if not gaps else '⚠ '} {api}  字段 {len(all_fields)} 个，缺口 {len(gaps)}"
              f"  ({', '.join(u[0] for u in uses[:3])}{'…' if len(uses) > 3 else ''})")
        if gaps:
            print(f"   缺: {', '.join(gaps[:18])}{' …' if len(gaps) > 18 else ''}")
        report.append({"api": api, "consumers": [u[0] for u in uses],
                       "fields": sorted(all_fields), "gaps": gaps})

    print(f"\n合计契约缺口字段：{total_gap}")
    if a.json:
        Path(a.json).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"明细写入 {a.json}")
    return 1 if total_gap else 0


if __name__ == "__main__":
    sys.exit(main())
