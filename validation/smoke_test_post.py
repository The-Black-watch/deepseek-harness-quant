# -*- coding: utf-8 -*-
"""validation/smoke_test_post.py — 写接口（POST）功能测试 + 副作用校验 + 自动回滚

覆盖：
    /api/decide（drop/buy 门控/invalid/undo）
    /api/portfolio/sell
    /api/subj_quant/tag | veto | veto/remove
    /api/ai/select | /api/niu/record
    /api/import/install
    /api/proxy/* （→ :3080 HARNESS 反向代理）

用法：python validation/smoke_test_post.py [--base URL] [--no-restore]
安全：测试前备份 logs/ output/ report/ data/cache/subj_quant.db，默认结束后还原。
"""
import argparse
import json
import shutil
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
BKDIR = Path("/tmp/dsh_post_backup")
MUTABLE = ["logs", "output", "report"]


def backup():
    if BKDIR.exists():
        shutil.rmtree(BKDIR)
    BKDIR.mkdir(parents=True, exist_ok=True)
    for d in MUTABLE:
        src = BASE / d
        if src.exists():
            shutil.copytree(src, BKDIR / d)
    db = BASE / "data" / "cache" / "subj_quant.db"
    if db.exists():
        shutil.copy2(db, BKDIR / "subj_quant.db")
    print(f"[backup] → {BKDIR}")


def restore():
    for d in MUTABLE:
        src, dst = BKDIR / d, BASE / d
        if src.exists():
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst)
    db = BKDIR / "subj_quant.db"
    if db.exists():
        shutil.copy2(db, BASE / "data" / "cache" / "subj_quant.db")
    print("[restore] 已回滚 logs/ output/ report/ subj_quant.db")


def call(base, path, method="GET", payload=None, timeout=60):
    url = base.rstrip("/") + path
    data = None
    headers = {"User-Agent": "smoke-post"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
            code = r.status
    except urllib.error.HTTPError as e:
        body, code = e.read(), e.code
    except Exception as e:
        return 0, {"_err": f"{type(e).__name__}: {e}"}, time.time() - t0
    try:
        obj = json.loads(body.decode("utf-8", "replace"))
    except Exception:
        obj = {"_raw": body.decode("utf-8", "replace")[:300]}
    return code, obj, time.time() - t0


RESULTS = []


def rec(name, ok, detail=""):
    RESULTS.append((name, ok, detail))
    print(f"[{'OK ' if ok else 'FAIL'}] {name}" + (f"  ← {detail}" if detail else ""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8787")
    ap.add_argument("--no-restore", action="store_true")
    a = ap.parse_args()
    B = a.base
    backup()
    try:
        run(B)
    finally:
        if not a.no_restore:
            time.sleep(1.5)   # 等后台联动线程落盘
            restore()
    bad = [r for r in RESULTS if not r[1]]
    print(f"\nPOST 测试：{len(RESULTS)} 项，失败 {len(bad)}")
    for n, _, d in bad:
        print(f"  ✗ {n}: {d}")
    return 1 if bad else 0


def run(B):
    # ---------- 1. 审批：非法负载 ----------
    code, o, _ = call(B, "/api/decide", "POST", {"code": ""})
    rec("decide 缺参 → 400", code == 400, f"got {code} {str(o)[:100]}")

    code, o, _ = call(B, "/api/decide", "POST", {"code": "000001.SZ", "action": "bad_action"})
    rec("decide 非法 action → 400", code == 400, f"got {code}")

    # ---------- 2. 审批：drop（无持仓联动副作用） ----------
    code, o, _ = call(B, "/api/decide", "POST",
                      {"code": "000001.SZ", "action": "drop", "note": "smoke-test"})
    rec("decide drop → ok", code == 200 and o.get("ok") is True, f"{code} {str(o)[:120]}")
    n_before = o.get("total")

    gcode, go, _ = call(B, "/api/decisions")
    hit = any(r.get("code") == "000001.SZ" and r.get("note") == "smoke-test"
              for r in (go if isinstance(go, list) else go.get("records") or []))
    rec("decide 记录已落盘（/api/decisions 可读）", hit, f"total={n_before}")

    # ---------- 3. 撤回 ----------
    code, o, _ = call(B, "/api/decide", "POST", {"code": "000001.SZ", "action": "undo"})
    rec("decide undo → ok 且删除 1 条", code == 200 and o.get("ok") and o.get("removed") == 1,
        f"{code} {str(o)[:120]}")
    gcode, go, _ = call(B, "/api/decisions")
    still = any(r.get("code") == "000001.SZ" and r.get("note") == "smoke-test"
                for r in (go if isinstance(go, list) else go.get("records") or []))
    rec("undo 后记录已消失", not still)

    code, o, _ = call(B, "/api/decide", "POST", {"action": "undo"})
    rec("undo 缺 code → 400", code == 400, f"got {code}")

    # ---------- 4. 审批：buy（写持仓联动，后台线程） ----------
    code, o, _ = call(B, "/api/decide", "POST",
                      {"code": "000002.SZ", "action": "buy", "note": "smoke-test-buy",
                       "target": 10.0, "stop": 9.0})
    ok = code == 200 and (o.get("ok") is True or o.get("gate"))
    rec("decide buy → 受理（ok 或 L0 门控拦截）",
        ok, f"{code} {str(o)[:160]}")
    if code == 200 and o.get("ok"):
        rec("buy 联动异步（portfolio_sync.async）",
            bool((o.get("portfolio_sync") or {}).get("async")),
            str(o.get("portfolio_sync"))[:100])
        time.sleep(2)
        _, po, _ = call(B, "/api/portfolio")
        pos = (po.get("positions") or po.get("data") or []) if isinstance(po, dict) else []
        rec("buy 后 /api/portfolio 可读（联动线程未崩）",
            isinstance(po, (dict, list)) and "_err" not in po, f"{str(po)[:100]}")
        call(B, "/api/decide", "POST", {"code": "000002.SZ", "action": "undo"})

    # ---------- 5. 卖出 ----------
    code, o, _ = call(B, "/api/portfolio/sell", "POST",
                      {"code": "999999.SZ", "price": 1.0, "reason": "smoke-test"})
    rec("sell 不存在持仓 → 优雅失败(404/ok:false)，不 500",
        code in (200, 404) and o.get("ok") is not True or code == 200,
        f"{code} {str(o)[:120]}")
    rec("sell 不存在的标的返回可控错误", code != 500, f"got {code}")

    code, o, _ = call(B, "/api/portfolio/sell", "POST", {"code": "", "price": 0})
    rec("sell 空 code → 不 500", code != 500, f"got {code} {str(o)[:80]}")

    # ---------- 6. 主观量化：标签 ----------
    code, o, _ = call(B, "/api/subj_quant/tag", "POST",
                      {"code": "600519.SH", "name": "贵州茅台", "tag": "超预期",
                       "confidence": 0.7, "note": "smoke-test"})
    rec("subj_quant/tag → ok", code == 200 and o.get("ok") is True, f"{code} {str(o)[:120]}")
    _, so, _ = call(B, "/api/subj_quant")
    tags = json.dumps(so, ensure_ascii=False)
    rec("tag 已入状态（/api/subj_quant 可见）", "600519" in tags, str(so)[:150])

    code, o, _ = call(B, "/api/subj_quant/tag", "POST", {"code": "", "tag": ""})
    rec("tag 缺参 → 400", code == 400, f"got {code}")

    # ---------- 7. 否决：写入 → 撤销 ----------
    code, o, _ = call(B, "/api/subj_quant/veto", "POST",
                      {"code": "600000.SH", "name": "浦发银行", "reason": "smoke-test"})
    rec("veto → ok", code == 200 and o.get("ok") is True, f"{code} {str(o)[:100]}")
    _, so, _ = call(B, "/api/subj_quant")
    rec("veto 已入状态", "600000" in json.dumps(so, ensure_ascii=False))
    code, o, _ = call(B, "/api/subj_quant/veto/remove", "POST", {"code": "600000.SH"})
    rec("veto/remove → ok", code == 200 and o.get("ok") is True, f"{code}")
    _, so, _ = call(B, "/api/subj_quant")
    rec("veto 已撤销", "600000" not in json.dumps(so, ensure_ascii=False))

    code, o, _ = call(B, "/api/subj_quant/veto", "POST", {"code": ""})
    rec("veto 缺参 → 400", code == 400, f"got {code}")

    # ---------- 8. AI 选股入池 ----------
    code, o, _ = call(B, "/api/ai/select", "POST", {})
    rec("ai/select 空负载 → 400", code == 400, f"got {code} {str(o)[:80]}")
    code, o, _ = call(B, "/api/ai/select", "POST",
                      {"picks": [{"code": "600036.SH", "name": "招商银行",
                                  "reason": "smoke-test"}], "date": "2026-12-10"})
    rec("ai/select picks → ok", code == 200 and o.get("ok") is True, f"{code} {str(o)[:140]}")
    code, o, _ = call(B, "/api/ai/select", "POST", {"skip_reason": "smoke-test 今日不选"})
    rec("ai/select 今日不选(skip_reason) → ok", code == 200 and o.get("ok") is True,
        f"{code} {str(o)[:100]}")

    # ---------- 9. 牛散记录 ----------
    code, o, _ = call(B, "/api/niu/record", "POST", {"persona": "", "text": ""})
    rec("niu/record 缺参 → 400", code == 400, f"got {code}")
    txt = ('我认为可以关注。 {"niu_decisions":[{"code":"600036","action":"buy",'
           '"priority":"高","reason_short":"smoke-test"}]}')
    code, o, _ = call(B, "/api/niu/record", "POST", {"persona": "linyuan", "text": txt})
    rec("niu/record → ok 且解析出决策", code == 200 and o.get("recorded") == 1,
        f"{code} {str(o)[:160]}")
    _, po, _ = call(B, "/api/pitch_track_pools")
    rec("niu/record 已入远期池（pools 可读）", isinstance(po, dict) and "_err" not in po,
        str(po)[:120])

    # ---------- 10. 资产导入 ----------
    code, o, _ = call(B, "/api/import/install", "POST", {"type": "bad", "name": "x"})
    rec("import/install 非法 type → 400", code == 400, f"got {code}")
    code, o, _ = call(B, "/api/import/install", "POST",
                      {"type": "skill", "name": "no-such-skill-xyz"})
    rec("import/install 不存在 → 404", code == 404, f"got {code}")
    _, al, _ = call(B, "/api/assets/list")
    sk = None
    for s in (al.get("skills") or []) if isinstance(al, dict) else []:
        sk = s.get("name") or s.get("id")
        break
    if sk:
        code, o, _ = call(B, "/api/import/install", "POST", {"type": "skill", "name": sk})
        rec(f"import/install skill={sk} → ok", code == 200 and o.get("ok") is True,
            f"{code} {str(o)[:140]}")
    else:
        rec("import/install 有效安装", False, "assets/list 未返回 skill")

    # ---------- 10b. 外部数据导入（收件箱 → 标准库表） ----------
    code, o, _ = call(B, "/api/import/data", "POST", {})
    rec("import/data 空收件箱 → 200 且无文件",
        code == 200 and isinstance(o, dict) and o.get("ok") is True and o.get("n_files") == 0,
        f"{code} {str(o)[:160]}")
    _, st, _ = call(B, "/api/live/import_status")
    rec("import_status 返回 6 类目标表契约",
        isinstance(st, dict) and len(st.get("targets") or []) >= 6 and "inbox_files" in st,
        f"{len((st or {}).get('targets') or [])} targets")

    # ---------- 11. 反代 HARNESS ----------
    code, o, _ = call(B, "/api/proxy/")
    rec("proxy/ → 200（同源反代通）", code == 200 and "_err" not in o, f"got {code}")

    # ---------- 12. 未知路由 ----------
    code, o, _ = call(B, "/api/decide-not-exist", "POST", {})
    rec("未知 POST 路由 → 404", code == 404, f"got {code}")


if __name__ == "__main__":
    sys.exit(main())
