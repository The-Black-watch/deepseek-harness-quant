# -*- coding: utf-8 -*-
"""data/paths.py — 数据文件路径唯一真源（缓存目录相关）

背景：
    缓存目录本来由 data/cache.py 的 CACHE_DIR 统一解析（LWQUANT_CACHE_DIR >
    params.yaml data.cache_dir > data/cache），但不少模块把它写死成
    `r"data/cache/finance_quality.db"`。一旦切到演示目录（LWQUANT_CACHE_DIR=data/demo）
    或用户自带数据目录，这些模块读到的是空库 → 面板永远"无数据"，且导入的新数据
    也读不到（导入写 cache_dir，读取读 data/cache，两边错位）。

    本模块只做一件事：把「库文件名 → 真实路径」收敛成唯一入口。

用法：
    from data.paths import cache_db
    con = sqlite3.connect(str(cache_db("finance_quality.db")))
"""
from pathlib import Path

from data.cache import CACHE_DIR

__all__ = ["BASE", "CACHE_DIR", "cache_db", "inbox_dir"]

BASE = Path(__file__).resolve().parent.parent


def cache_db(name: str) -> Path:
    """缓存目录下的库文件绝对路径（不创建、不检查存在）"""
    p = Path(str(name))
    return p if p.is_absolute() else (CACHE_DIR / p)


def inbox_dir() -> Path:
    """外部文件导入收件箱（不存在则创建）"""
    d = BASE / "data" / "inbox"
    d.mkdir(parents=True, exist_ok=True)
    return d
