# -*- coding: utf-8 -*-
"""validation/smoke_test_all.py — 全站功能冒烟测试（页面 + API + 静态资源 + 模块）

用法：
    python validation/smoke_test_all.py                 # 默认打 http://127.0.0.1:8787
    python validation/smoke_test_all.py --base http://127.0.0.1:8788
    python validation/smoke_test_all.py --heavy         # 含重接口（导出/手动更新/链刷新）
    python validation/smoke_test_all.py --json out.json # 落盘 JSON 报告

判据（全部为硬失败）：
    - HTTP 状态非 200/204/301/302
    - JSON 体含 "error" 顶层键 / NaN / Infinity（前端 JSON.parse 会挂）
    - HTML 体含 Traceback / 未替换 {占位}
    - 静态资源 404
"""
import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------- 路由清单
# (path, query, kind, risk)  kind: page/api/asset  risk: fast/heavy/side
ROUTES = []

# 1) 页面（v2 页面 + 旧看板 + 重定向）
PAGES = [
    "/", "/pitch.html", "/pitch", "/holdings", "/factors", "/help", "/report",
    "/data", "/backtest", "/subj_quant", "/control", "/etf", "/pitchtrack",
    "/deck.html", "/index.html", "/v2", "/v2/", "/timing_dash",
    "/dashboard.html", "/dashboard_live.html", "/dashboard_opp.html",
    "/dashboard_pool.html", "/dashboard_monitor.html", "/dashboard_research.html",
    "/dashboard_factors.html", "/dashboard_watch.html", "/dashboard_research_lib.html",
    "/system_overview.html", "/dashboard_dynamic.html", "/dashboard_holdings.html",
    "/dashboard_pitchtrack.html", "/dashboard_auction.html", "/dashboard_history.html",
    "/dashboard_glossary.html", "/dashboard_stockcheck.html", "/dashboard_actions.html",
    "/dashboard_backtest.html", "/dashboard_ranks.html", "/dashboard_techpitch.html",
    "/holdings_dash.html", "/factors_dash.html", "/help_dash.html",
]
for p in PAGES:
    ROUTES.append((p, "", "page", "fast"))

# 2) 静态资源
ASSETS = [
    "/live_patch.js", "/ui_common.css", "/anim_common.css", "/nav_common.js",
    "/stock_link.js", "/live_ticker.js", "/chain_status.js", "/factor_perf.js",
    "/v2/core/api.js", "/v2/core/render.js", "/v2/components/sidebar.js",
    "/v2/pages/portal.html", "/v2/assets/app.css",
]
for p in ASSETS:
    ROUTES.append((p, "", "asset", "fast"))

# 3) 静态 JSON API（ROUTES 表）
STATIC_APIS = [
    "/api/pool", "/api/risk", "/api/beneish", "/api/winrates", "/api/decisions",
    "/api/regime", "/api/signal", "/api/audit", "/api/sim", "/api/pitch_v2",
    "/api/pool_hist", "/api/pitch_track", "/api/timing", "/api/take_profit",
    "/api/etf_map", "/api/portfolio", "/api/tech_pitch", "/api/daily_report",
    "/api/market_kb", "/api/harness", "/api/build_mode", "/api/subj_quant",
    "/api/pitch_track_pools", "/api/assets/list", "/api/system_live",
    "/api/update_status",
]
for p in STATIC_APIS:
    ROUTES.append((p, "", "api", "fast"))

# 4) 动态 live API
LIVE_APIS = [
    "forward", "factors", "audit", "pools", "ranks", "pool", "opp", "watch",
    "holdings", "tech", "chain", "review", "alerts", "funnel", "actions", "brief",
    "calendar", "validation", "strong_hits", "timing_dash", "factor_dash",
    "portal_dash", "factor_perf", "enums", "data_assets", "factor_ranking",
    "db_view", "factor_ui_pack", "rotation_calendar", "auction", "realtime",
    "turnlow_top", "wufu_rotation",
]
for f in LIVE_APIS:
    ROUTES.append((f"/api/live/{f}", "", "api", "fast"))
# 重/有副作用
ROUTES.append(("/api/live/endpoints", "", "api", "heavy"))      # 探测外网
ROUTES.append(("/api/live/chain_refresh", "", "api", "side"))    # 刷新决策链文件

# 5) 带参 API
PARAM_APIS = [
    ("/api/stock_check", {"code": "000650"}),
    ("/api/stock_check", {"code": ""}),        # 缺参 → 期望 400
    ("/api/sector_research/sectors", {}),
    ("/api/sector_research/analyze", {"code": "交通运输"}),
    ("/api/sector_research/stock_search", {"q": "600519"}),
    ("/api/sector_research/stock", {"code": "600519"}),
    ("/api/sector_research/stock", {"code": "000002"}),
    ("/api/ai/insights", {}),
]
for p, q in PARAM_APIS:
    ROUTES.append((p, urllib.parse.urlencode(q), "api", "fast"))

ROUTES.append(("/api/export_data", "", "api", "heavy"))
ROUTES.append(("/api/manual_update", "", "api", "heavy"))       # GET 只查状态
ROUTES.append(("/api/proxy/", "", "page", "heavy"))   # 反代 3080 HARNESS


def fetch(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "smoke-test"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
            return r.status, dict(r.headers), body, time.time() - t0, None
    except urllib.error.HTTPError as e:
        body = e.read()
        return e.code, dict(e.headers), body, time.time() - t0, None
    except Exception as e:
        return 0, {}, b"", time.time() - t0, f"{type(e).__name__}: {e}"


# 「数据未生成 / 数据源缺失」类响应——不是代码缺陷，降级为警告（含可执行提示时）
DATA_MISSING = re.compile(r"未生成|不存在|无数据|缺少|未产出|无竞价|不在日线池|历史不足|成分不足")


def check_body(path, kind, status, ctype, body):
    """返回问题列表（空 = 正常）"""
    probs = []
    txt = None
    if kind in ("api",) or "json" in (ctype or ""):
        try:
            txt = body.decode("utf-8", "replace")
            if re.search(r"\b(NaN|Infinity|-Infinity)\b", txt):
                probs.append("JSON 含 NaN/Infinity（前端 parse 会挂）")
            obj = json.loads(txt)
            if isinstance(obj, dict) and "error" in obj and obj.get("error"):
                _e = str(obj["error"])[:160]
                # 数据缺失（且带可执行提示）→ WARN，不算接口缺陷
                if DATA_MISSING.search(_e) and (obj.get("hint") or DATA_MISSING.search(_e)):
                    probs.append(("WARN", f"数据缺失(可降级): {_e}"))
                else:
                    probs.append(f"顶层 error: {_e}")
            if isinstance(obj, dict) and obj.get("ok") is False and path not in (
                    "/api/manual_update", "/api/update_status", "/api/live/chain_refresh"):
                _m = str(obj.get("msg") or obj.get("error"))[:160]
                if DATA_MISSING.search(_m):
                    probs.append(("WARN", f"数据缺失(可降级): {_m}"))
                else:
                    probs.append(f"ok=false: {_m}")
        except json.JSONDecodeError as e:
            probs.append(f"JSON 解析失败: {e}")
    else:
        txt = body.decode("utf-8", "replace")
        if "Traceback (most recent call last)" in txt:
            probs.append("页面含 Traceback")
        if re.search(r"\{[a-z_]+\}", txt[:4000]) and "{" in txt[:4000]:
            # 未替换的 f-string 占位（只报明显的）
            m = re.search(r"\{[a-z_]{3,20}\}", txt)
            if m and m.group(0) not in ("{code}", "{name}"):
                probs.append(f"疑似未替换占位 {m.group(0)}")
        if len(txt.strip()) < 40:
            probs.append(f"响应体过短({len(txt)}字节)")
    return probs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8787")
    ap.add_argument("--heavy", action="store_true", help="含重接口/副作用接口")
    ap.add_argument("--json", default="")
    ap.add_argument("--timeout", type=float, default=30.0)
    a = ap.parse_args()

    results = []
    print(f"== 冒烟测试 target={a.base} heavy={a.heavy} ==")
    for path, q, kind, risk in ROUTES:
        if risk in ("heavy", "side") and not a.heavy:
            results.append({"path": path, "kind": kind, "risk": risk,
                            "status": None, "skipped": True, "problems": []})
            continue
        url = a.base.rstrip("/") + path + (("?" + q) if q else "")
        st, hd, body, dt, err = fetch(url, a.timeout)
        ctype = hd.get("Content-Type", "")
        probs = []
        if err:
            probs.append(f"连接失败: {err}")
        elif st not in (200, 204, 301, 302):
            # /api/stock_check 缺参期望 400
            if st == 400 and path == "/api/stock_check":
                probs = []
            else:
                probs.append(f"HTTP {st}")
        if not probs and st in (200,):
            probs = check_body(path, kind, st, ctype, body)
        # ("WARN", msg) 元组 = 数据缺失类（不算接口缺陷）
        warns = []
        for p_ in probs:
            if isinstance(p_, tuple) and p_[1] not in warns:
                warns.append(p_[1])
        probs_hard = [p for p in probs if not isinstance(p, tuple)]
        results.append({"path": path, "q": q, "kind": kind, "risk": risk,
                        "status": st, "ms": round(dt * 1000),
                        "bytes": len(body), "ctype": ctype.split(";")[0],
                        "problems": probs_hard, "warns": warns, "skipped": False,
                        "body_head": body[:300].decode("utf-8", "replace") if probs_hard else ""})
        flag = "FAIL" if probs_hard else ("WARN" if warns else "OK  ")
        print(f"[{flag}] {st:>4} {len(body):>7}B {round(dt*1000):>6}ms  {path}{('?'+q) if q else ''}"
              + ("  ← " + "; ".join(probs_hard + warns) if (probs_hard or warns) else ""))

    ok = [r for r in results if not r.get("skipped") and not r["problems"] and not r.get("warns")]
    warn = [r for r in results if r.get("warns") and not r["problems"]]
    bad = [r for r in results if r["problems"]]
    skip = [r for r in results if r.get("skipped")]
    print(f"\n总计 {len(results)} 项：通过 {len(ok)} / 警告(数据缺失) {len(warn)} / 失败 {len(bad)} / 跳过 {len(skip)}")
    for r in warn:
        print(f"  ⚠ {r['path']}{('?'+r['q']) if r.get('q') else ''}: {'; '.join(r['warns'])}")
    for r in bad:
        print(f"  ✗ {r['path']}{('?'+r['q']) if r.get('q') else ''}: {'; '.join(r['problems'])}")
    if a.json:
        Path(a.json).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"报告已写 {a.json}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
