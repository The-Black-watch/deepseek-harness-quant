# -*- coding: utf-8 -*-
"""data/app_config.py — 全站配置读取唯一入口（动态化铁律：阈值/清单不进代码）

为什么需要它：
    原来同一个业务阈值散落在多处硬编码（例：L0 防御期门控 score<40 同时出现在
    deck/deck_server.py 的硬拦截、ui_v2/components/decide.js 的前端二次确认、
    factors/policy/timing_system.py 的档位说明）——改一处漏一处。

用法：
    from data.app_config import get
    thr = get("risk.defensive_score_min", 40)      # 点号路径；缺失回退默认值
    cfg = get("risk", {})                           # 整段

规则（与 AGENTS.md 一致）：
    · params.yaml 优先，缺失回退 params.yaml.example（开源包/演示模式不崩溃）
    · 解析失败 → 返回默认值并打一条警告，绝不让调用方 500
    · 进程内缓存，首次读取后不再重复解析
"""
import os
import threading
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

_LOCK = threading.Lock()
_CACHE = {"cfg": None, "src": None, "loaded": False}


def _load():
    if _CACHE["loaded"]:
        return _CACHE["cfg"]
    with _LOCK:
        if _CACHE["loaded"]:
            return _CACHE["cfg"]
        cfg, src = {}, None
        # 环境变量可指向外部配置目录（发布包/测试隔离）
        extra = os.environ.get("LWQUANT_CONFIG_DIR")
        cands = []
        if extra:
            cands += [Path(extra) / "params.yaml", Path(extra) / "params.yaml.example"]
        cands += [BASE / "config" / "params.yaml", BASE / "config" / "params.yaml.example"]
        for p in cands:
            if not p.exists():
                continue
            try:
                import yaml
                cfg = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
                src = str(p)
                break
            except Exception as e:
                print(f"[app_config] 解析 {p} 失败：{e} → 继续回退")
        _CACHE.update({"cfg": cfg if isinstance(cfg, dict) else {}, "src": src, "loaded": True})
        return _CACHE["cfg"]


def source():
    """当前生效的配置文件路径（None=全部缺失，用内置默认）"""
    _load()
    return _CACHE["src"]


def get(path: str, default=None):
    """点号路径取值：get("risk.defensive_score_min", 40)"""
    cur = _load()
    for part in str(path).split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return default if cur is None else cur


def all_config() -> dict:
    return dict(_load())
