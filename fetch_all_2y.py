# -*- coding: utf-8 -*-
"""全市场沪深A股最近2年日线下载器（新浪免费源，断点续传 + 并发 + 重试）。

数据源：akshare.stock_zh_a_daily（新浪，前复权 qfq）。
列表：akshare.stock_zh_a_spot（新浪全市场快照，含全部A股代码/名称）。
写库：data.cache.DailyCache.put_daily_batch → data/demo/bars.db 的 daily_bar 表。

字段换算：新浪 turnover(小数) ×100 → turn；preclose=前收；pct_chg=涨跌幅%；
is_st 由名称含 ST 判断。断点续传以 bar_meta 中该股 end_date >= 目标末日为准。

用法：
  python fetch_all_2y.py            # 正常下载（并发 8）
  python fetch_all_2y.py --workers 6
  python fetch_all_2y.py --start 2024-12-10 --end 2026-12-10
"""
import os
# 清代理（新浪接口走直连更稳）
for _k in ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"]:
    os.environ.pop(_k, None)

# ★2026-12-10 修复：新浪接口偶发请求挂起（无超时 → 进程假死 CPU 0%）。
# 全局 socket 超时 25s：挂起请求超时抛异常 → fetch_one 重试 3 次 → 仍失败记入 failed 清单继续下一只。
import socket
socket.setdefaulttimeout(25)

import sys
import sqlite3          # ★修复：main() 末尾汇总段用了 sqlite3，但此前只在 already_done() 内局部导入 → 每次全量下载收尾必 NameError
import time
import argparse
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

from data.cache import DailyCache

DB_PATH = str(BASE / "data" / "demo" / "bars.db")
PROGRESS = BASE / "output" / "fetch_all_progress.jsonl"
FAILED = BASE / "output" / "fetch_all_failed.jsonl"
LOCK = threading.Lock()
_cache = None
_print_lock = threading.Lock()


def log(msg):
    with _print_lock:
        print(msg, flush=True)


def get_cache():
    global _cache
    if _cache is None:
        _cache = DailyCache(db_path=DB_PATH)
    return _cache


def load_universe():
    """全市场沪深A股代码+名称（过滤 B股/指数/基金，只留 60/00/30/68 开头）"""
    import akshare as ak
    df = ak.stock_zh_a_spot()
    out = {}
    for _, r in df.iterrows():
        code = str(r["代码"]).strip()
        name = str(r["名称"]).strip()
        if not (code[:2] in ("sh", "sz")):
            # 快照里代码常是 600519 纯数字，补前缀
            if code[:1] in ("6",):
                code = "sh" + code
            elif code[:1] in ("0", "3"):
                code = "sz" + code
            else:
                continue
        num = code[2:]
        # 沪深A股：沪市主板60/科创68，深市主板00/创业30；排除B股(900/200)
        if not (num.startswith(("60", "68", "00", "30"))):
            continue
        if num.startswith(("900", "200")):
            continue
        std = code[:2].upper() + "." + num  # sh600519 -> SH.600519
        out[std] = name
    return out


def already_done(code, end_date):
    """断点续传：bar_meta 里该股 end_date 视为完成。
    ★2026-12-10 修复：目标末日若为周末/假期，实际最后交易日 < end_date，
    原判 >= end_date 永远 False → 每次重启重复下载已完成的股票。
    改为 end_date 回推 5 天比较（12-29 >= 12-26 → 跳过）。
    ★code 参数为前缀式 'SH.600059'，bar_meta 用后缀式 '600059.SH'，需转换。"""
    try:
        import sqlite3
        from datetime import datetime, timedelta
        _num, _suf = code.split(".")
        code = f"{_num}.{_suf}"
        cutoff = (datetime.strptime(end_date, "%Y-%m-%d") - timedelta(days=5)).strftime("%Y-%m-%d")
        con = sqlite3.connect(DB_PATH)
        row = con.execute(
            "SELECT end_date, rows FROM bar_meta WHERE code=? AND adjust='qfq'",
            (code,)).fetchone()
        con.close()
        if row and row[0] and str(row[0]) >= cutoff and (row[1] or 0) > 100:
            return True
    except Exception:
        pass
    return False


def fetch_one(std_code, name, start_date, end_date, max_retry=3):
    """下载单只 → 补齐字段 → 返回标准 DataFrame"""
    import akshare as ak
    sym = std_code.lower().replace(".", "")  # SH.600519 -> sh600519
    for attempt in range(max_retry):
        try:
            df = ak.stock_zh_a_daily(symbol=sym, start_date=start_date,
                                     end_date=end_date, adjust="qfq")
            if df is None or df.empty:
                return None, "empty"
            df = df.copy()
            df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
            df = df.sort_values("date").reset_index(drop=True)
            for c in ("open", "high", "low", "close", "volume", "amount", "turnover"):
                df[c] = pd.to_numeric(df[c], errors="coerce")
            # preclose：前一交易日收盘；首日退化为 open
            df["preclose"] = df["close"].shift(1)
            df.loc[df.index[0], "preclose"] = df.loc[df.index[0], "open"]
            df["pct_chg"] = (df["close"] - df["preclose"]) / df["preclose"].replace(0, float("nan")) * 100
            # 新浪 turnover 是小数（0.0032=0.32%）→ ×100
            df["turn"] = df["turnover"] * 100
            df["is_st"] = 1 if ("ST" in name.upper() or "退" in name) else 0
            # ★2026-12-10 统一代码格式：写入用后缀式 '600059.SH'（与原库 2024+ 数据一致）。
            # 此前写 'SH.600059' 前缀式导致同股历史/现价数据分裂在两个 code 下，系统查不到历史。
            _num, _suf = std_code.split(".")
            df["code"] = f"{_num}.{_suf}"
            std_code = df["code"]
            std = df[["code", "date", "open", "high", "low", "close", "preclose",
                      "volume", "amount", "turn", "pct_chg", "is_st"]].copy()
            std = std.dropna(subset=["open", "high", "low", "close"])
            return std, None
        except Exception as e:
            if attempt == max_retry - 1:
                return None, repr(e)[:200]
            time.sleep(1.0 * (attempt + 1))
    return None, "unknown"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--start", default="2024-12-10")
    ap.add_argument("--end", default=datetime.now().strftime("%Y-%m-%d"))
    ap.add_argument("--force", action="store_true", help="忽略断点续传，重新下载全部")
    args = ap.parse_args()

    PROGRESS.parent.mkdir(parents=True, exist_ok=True)
    log(f"[初始化] 日期区间 {args.start} ~ {args.end}, 并发 {args.workers}, 库 {DB_PATH}")

    log("[1/3] 拉取全市场股票列表...")
    universe = load_universe()
    log(f"  沪深A股数量: {len(universe)}")

    # 断点续传：过滤已完成
    todo = []
    skipped = 0
    for code, name in universe.items():
        if not args.force and already_done(code, args.end):
            skipped += 1
            continue
        todo.append((code, name))
    # ★2026-12-10 用户要求：主板优先（非创业板300/301、科创板688/689），组内小盘股优先。
    # 小盘 proxy：库内近 20 日日均成交额（volume×close）升序；无 proxy 的排最后（保守不插队）。
    try:
        con = sqlite3.connect(DB_PATH)
        proxy = dict(con.execute(
            "SELECT code, AVG(volume*close) FROM daily_bar WHERE date >= '2026-11-01' GROUP BY code"))
        con.close()
    except Exception:
        proxy = {}
    MAIN = ("000", "001", "002", "600", "601", "603", "605")

    def num6(code):
        # 兼容两种格式：库内 '000711.SZ'（后缀式） / akshare 'SH.600059'（前缀式）
        return code.split(".")[1] if code[:2] in ("SH", "SZ", "BJ") and "." in code[2:] else code.split(".")[0]

    todo.sort(key=lambda it: (0 if num6(it[0])[:3] in MAIN else 1,
                              proxy.get(num6(it[0]) + "." + ("SZ" if num6(it[0]).startswith(("0", "3")) else "SH"), float("inf"))))
    log(f"  排序: 主板 {sum(1 for t in todo if num6(t[0])[:3] in MAIN)} 只优先, 创业板/科创板靠后; 组内按成交额升序(小盘优先)")
    log(f"[2/3] 待下载 {len(todo)} 只, 已完成跳过 {skipped} 只")

    cache = get_cache()
    ok = 0
    fail = 0
    t0 = time.time()

    def work(item):
        code, name = item
        try:
            df, err = fetch_one(code, name, args.start, args.end)
            if df is None or df.empty:
                return code, name, 0, err or "empty"
            n = cache.put_daily_batch(df, adjust="qfq", source="sina")
            return code, name, n, None
        except Exception as _e:
            # ★2026-12-10：单只失败（写锁/网络/格式）不能炸掉整个抓取循环——
            #   原实现异常会冒到 fut.result() 直接把 as_completed 循环打断，整批 5000 只白跑
            return code, name, 0, f"{type(_e).__name__}: {str(_e)[:80]}"

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(work, it): it for it in todo}
        for i, fut in enumerate(as_completed(futs), 1):
            try:
                code, name, n, err = fut.result()
            except Exception as _e:      # 兜底：work 内部已 try，这里再护一层
                code, name, n, err = "?", "?", 0, f"{type(_e).__name__}: {str(_e)[:60]}"
            with LOCK:
                if err:
                    fail += 1
                    with open(FAILED, "a", encoding="utf-8") as f:
                        f.write(f'{{"code":"{code}","name":"{name}","err":"{err}"}}\n')
                else:
                    ok += 1
                with open(PROGRESS, "a", encoding="utf-8") as f:
                    f.write(f'{{"i":{i},"code":"{code}","rows":{n},"err":{str(bool(err)).lower()}}}\n')
                if i % 50 == 0 or i == len(todo):
                    elapsed = time.time() - t0
                    rate = i / elapsed if elapsed else 0
                    log(f"  进度 {i}/{len(todo)}  成功{ok} 失败{fail}  "
                        f"{rate:.1f}只/s  已用{elapsed/60:.1f}min")

    # 汇总
    con = sqlite3.connect(DB_PATH)
    total_codes = con.execute("SELECT COUNT(DISTINCT code) FROM daily_bar").fetchone()[0]
    total_rows = con.execute("SELECT COUNT(*) FROM daily_bar").fetchone()[0]
    dmin, dmax = con.execute("SELECT MIN(date),MAX(date) FROM daily_bar").fetchone()
    con.close()
    log(f"[3/3] 完成: 本次成功 {ok}, 失败 {fail}, 耗时 {(time.time()-t0)/60:.1f}min")
    log(f"  库累计: {total_codes} 只, {total_rows} 行, 日期 {dmin} ~ {dmax}")
    if fail:
        log(f"  失败清单: {FAILED}")


if __name__ == "__main__":
    main()
