# -*- coding: utf-8 -*-
"""data/db.py — 只读数据库连接的唯一入口（写入冲突容错）

背景（2026-12-10 实测事故）：
    全站大量读路径写成 `sqlite3.connect(f"file:{db}?mode=ro&immutable=1")`。
    `immutable=1` 告诉 sqlite「这个文件不会再变」，于是它跳过锁与校验，直接读页。
    但数据更新（如 fetch_all_2y.py 灌 60 万行、dev_auto 增量）正在提交事务时，
    文件处于"半成品"状态 → 读取方拿到坏页 → `sqlite3.DatabaseError:
    database disk image is malformed`。

    实测后果：/api/live/ranks、/api/stock_check 等在数据更新期间直接 500。

策略（优先正确，其次快）：
    1) 普通只读连接 `mode=ro` + `PRAGMA query_only=1`，并做一次真实探活查询；
       失败若是 busy/locked → 短暂退避重试；若是 malformed/半成品 → 继续降级。
    2) 仍失败则退回 `immutable=1`（读得到就用，用于文件被外部锁定的老场景）。
    3) 全失败时抛最后一个异常，由调用方决定降级展示。
"""
import sqlite3
import time

__all__ = ["ro_connect", "query_one"]


def ro_connect(db, timeout=15, retries=2):
    """只读连接：先普通 ro（容忍写锁），再 immutable（历史兼容）"""
    last = None
    for attempt in range(max(1, retries)):
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=timeout)
            con.execute("PRAGMA query_only=1")
            con.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()   # 探活：真正读一页
            return con
        except Exception as e:
            last = e
            msg = str(e).lower()
            if "locked" in msg or "busy" in msg:
                time.sleep(0.4 * (attempt + 1))       # 写锁短暂，退避后重试
                continue
            break
    try:
        return sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True, timeout=5)
    except Exception:
        if last is not None:
            raise last
        raise


def query_one(db, sql, params=(), timeout=15):
    """一句话查单值（内部用 ro_connect，异常交给调用方）"""
    con = ro_connect(db, timeout=timeout)
    try:
        return con.execute(sql, params).fetchone()
    finally:
        con.close()
