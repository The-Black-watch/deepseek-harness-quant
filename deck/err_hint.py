# -*- coding: utf-8 -*-
"""deck/err_hint.py — 接口降级（partial）与错误人话化的统一工具

背景：deck/live_api.py 有 100+ 处 `except: pass`，上游数据缺失时错误被吞掉，
      接口照样 200 返回空结构 —— 页面无法区分「今天没机会」和「数据没跑」，
      排查只能靠翻日志。本模块把这种"静默吞"改成显式降级：

用法（在 API 函数内）：
    from deck.err_hint import deg_reset, deg_add, deg_list, friendly
    deg_reset()                       # 函数入口清空本次请求的收集器
    try:
        ...
    except Exception as e:
        deg_add("spark 序列", e)      # 记录一段降级，不中断主流程

    out = {"ok": True, ...}
    out["degraded"] = deg_list()      # 返回给前端：哪几段缺数据 + 人话原因
    out["partial"] = bool(out["degraded"])

线程安全：使用 threading.local（deck_server 是 ThreadingHTTPServer，请求可能并发）。
"""
import threading

_L = threading.local()


def deg_reset():
    """清空当前线程的降级收集器（每个 API 调用开始时调用）"""
    _L.items = []


def deg_add(part: str, exc=None, hint: str = ""):
    """记录一次降级：part=哪一段（中文），exc=异常对象或文本，hint=补数据指引"""
    if not hasattr(_L, "items"):
        _L.items = []
    msg = friendly(exc) if exc is not None else ""
    item = {"part": part, "error": msg}
    if hint:
        item["hint"] = hint
    elif msg:
        h = hint_of(msg)
        if h:
            item["hint"] = h
    if not any(x.get("part") == part and x.get("error") == item["error"] for x in _L.items):
        _L.items.append(item)


def deg_list():
    return list(getattr(_L, "items", []) or [])


# ---------------------------------------------------------------- 报错人话化
# 数据库/文件缺失 → 可执行的补数据指引（与数据管道脚本名一一对应）
_HINTS = [
    # ★顺序敏感：具体表/库名必须排在泛化的 "no such table" 之前，否则只会命中泛化提示
    ("finance_report", "缺少财报数据（finance.db 无 finance_report 表）——接 Tushare 拉财报或跑 data/build_unified_db.py"),
    ("finance_ts", "缺少 PIT 财报库 finance_ts.db——跑 data/build_unified_db.py"),
    ("hist_mv", "缺少流通市值库 hist_mv.db——跑 data/build_hist_mv.py"),
    ("stock_basic", "缺少股票基础表 stock_basic.db——跑 data/build_stock_basic_sina.py"),
    ("daily_close.parquet", "缺少收盘价宽表——跑 data/build_daily_close_pivot.py"),
    ("bars.db", "缺少行情库 bars.db——跑 dev_auto.py --update 或接入数据源"),
    ("no such table", "底层数据表不存在——确认已跑该数据源的构建脚本（data/build_*.py）"),
    ("unable to open database file", "数据库文件缺失或无权限——检查 data/cache 下对应 .db"),
    ("Permission denied", "文件被占用（Windows 写锁）——稍后重试"),
    ("timed out", "上游超时——稍后重试"),
]


def friendly(exc) -> str:
    """把异常/文本压成人话（只做归类与截断，不做猜测）"""
    s = str(exc if exc is not None else "")
    s = s.strip().splitlines()[0] if s.strip() else ""
    for key, hint in _HINTS:
        if key.lower() in s.lower():
            return hint
    return s[:160]


def hint_of(msg: str) -> str:
    for key, hint in _HINTS:
        if key.lower() in str(msg).lower():
            return hint
    return ""


def degraded_api(fn):
    """装饰器：给 live_api 的聚合接口统一挂降级能力

    · 只在最外层调用时重置收集器（嵌套调用如 portal→timing 不会清空父级已记条目）
    · 函数抛异常 → 返回 {ok: False, error: 人话, hint: 补数据指引}（不 500）
    · 正常返回 dict → 附加 degraded / partial（父接口自动带上子接口的降级项）
    """
    def wrapper(*a, **kw):
        depth = getattr(_L, "depth", 0)
        if depth == 0:
            deg_reset()
        _L.depth = depth + 1
        base = len(deg_list())
        try:
            out = fn(*a, **kw)
        except Exception as e:
            msg = friendly(e)
            return {"ok": False, "error": msg,
                    "hint": hint_of(msg) or "见 /api/live/data_assets 数据资产体检",
                    "degraded": deg_list()[base:]}
        finally:
            _L.depth = depth
        items = deg_list()[base:]
        if isinstance(out, dict):
            if items:
                merged = list(out.get("degraded") or [])
                seen = {(x.get("part"), x.get("error")) for x in merged}
                for it in items:
                    if (it.get("part"), it.get("error")) not in seen:
                        merged.append(it)
                        seen.add((it.get("part"), it.get("error")))
                out["degraded"] = merged
            out["partial"] = bool(out.get("degraded"))
        return out
    wrapper.__name__ = getattr(fn, "__name__", "wrapper")
    wrapper.__doc__ = getattr(fn, "__doc__", "")
    return wrapper
