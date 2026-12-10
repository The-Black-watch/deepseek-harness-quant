# -*- coding: utf-8 -*-
"""data/import_external.py — 外部文件导入通道（不需要联网抓取）

为什么需要它：
    全站数据底座（bars.db / finance.db / finance_quality.db / stock_basic.db / hist_mv.db）
    原本只有"联网抓取"一条入口（Tushare/baostock/新浪）。没有 token 或接口挂掉时，
    beneish、sim_tracks、pool_layers、估值维度等面板永久空白，用户手上现有的
    Tushare 积分包 / Wind 导出 / 券商 CSV / 自制 Excel 却进不来。

本模块提供第二条入口：把文件丢进 data/inbox/ → 自动识别目标表 → 规范化 → 入库。

做的事（每一步都可 dry-run 预览）：
    1. 读文件：csv/tsv/txt/xlsx/xls/parquet/json 全支持，编码与分隔符自动嗅探
    2. 认列名：中文表头 / ts_code / trade_date / Tushare 原样字段 → 标准列（config/import_targets.yaml）
    3. 规范值：代码统一 '600519.SH'、日期统一 'YYYY-MM-DD'、百分数/小数按库内口径换算
    4. 校验：必填列、主键非空、价格>0、高低价关系、重复行、未知列提示
    5. 入库：按主键 INSERT OR REPLACE（幂等，重复导入不产生重复行）+ bar_meta 刷新
    6. 报告：logs/import_report_<ts>.json + logs/import_last.json，并给出"导完还需要跑什么"

安全约束：
    · 默认只做 dry-run（--check），必须显式 --apply 才写库
    · 只写配置里声明过的表；不执行任意 SQL；不越出缓存目录
    · 写入使用普通 sqlite 连接 + busy_timeout，与后台抓取任务并发时不会互相打坏

用法：
    python data/import_external.py --inbox --check          # 预览（不写库）
    python data/import_external.py --inbox --apply          # 执行
    python data/import_external.py --file ~/x.csv --check   # 单文件预览
    python data/import_external.py --file x.parquet --target quality --apply
    python data/import_external.py --status                 # 各目标表当前覆盖情况
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import pandas as pd

from data.cache import CACHE_DIR

__all__ = ["load_spec", "inbox_files", "import_file", "import_inbox", "status", "read_any", "detect_target"]

SPEC_PATH = BASE / "config" / "import_targets.yaml"
SPEC_EXAMPLE = BASE / "config" / "import_targets.yaml.example"
LOG_DIR = BASE / "logs"
REPORT_DIR = BASE / "logs"

TEXT_COLS = {"code", "date", "period", "month", "adjust", "source", "name",
             "industry", "status", "pub_date", "ipo_date", "out_date", "trade_date"}
INT_COLS = {"is_st"}
SUPPORTED_EXT = {".csv", ".tsv", ".txt", ".dat", ".xlsx", ".xls", ".parquet", ".json"}

_SPEC_CACHE: dict = {}


# ---------------------------------------------------------------- 配置

def load_spec() -> dict:
    """读取导入契约（import_targets.yaml → .example 兜底；缺失则内置最小默认）"""
    if _SPEC_CACHE.get("v"):
        return _SPEC_CACHE["v"]
    import os
    cands = []
    extra = os.environ.get("LWQUANT_CONFIG_DIR")
    if extra:
        cands += [Path(extra) / "import_targets.yaml", Path(extra) / "import_targets.yaml.example"]
    cands += [SPEC_PATH, SPEC_EXAMPLE]
    spec = {}
    for p in cands:
        if not p.exists():
            continue
        try:
            import yaml
            spec = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            if isinstance(spec, dict) and spec.get("targets"):
                spec["_src"] = str(p)
                break
        except Exception as e:
            print(f"[import] 解析 {p} 失败：{e} → 继续回退")
    if not spec.get("targets"):
        raise RuntimeError("缺少 config/import_targets.yaml（或 .example），无法确定导入目标表")
    _SPEC_CACHE["v"] = spec
    return spec


def inbox_path() -> Path:
    spec = load_spec()
    p = Path(str(spec.get("inbox_dir") or "data/inbox"))
    if not p.is_absolute():
        p = BASE / p
    p.mkdir(parents=True, exist_ok=True)
    return p


def inbox_files() -> list:
    """收件箱里可导入的文件（按修改时间倒序，忽略隐藏文件/临时文件）"""
    out = []
    for p in sorted(inbox_path().iterdir(), key=lambda x: -x.stat().st_mtime if x.is_file() else 0):
        if not p.is_file() or p.name.startswith(".") or p.suffix.lower() not in SUPPORTED_EXT:
            continue
        out.append({"name": p.name, "path": str(p), "size": p.stat().st_size,
                    "mtime": datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")})
    return out


# ---------------------------------------------------------------- 读文件

def read_any(path: Path, sheet=None, encoding=None) -> tuple:
    """读任意表格文件 → (DataFrame, meta)。编码/分隔符/工作表自动嗅探。"""
    spec = load_spec()
    suf = path.suffix.lower()
    meta = {"file": str(path), "ext": suf}
    if suf in (".csv", ".tsv", ".txt", ".dat"):
        enc_try = [encoding] if encoding else list(spec.get("encoding_try") or ["utf-8-sig", "gbk", "gb18030"])
        df = None
        for enc in enc_try:
            try:
                df = pd.read_csv(path, sep=None, engine="python", encoding=enc, dtype=str)
                meta.update(encoding=enc, sep="auto")
                break
            except UnicodeDecodeError:
                continue
            except Exception as e:
                meta["read_error"] = repr(e)[:200]
                break
        if df is None:
            df = pd.read_csv(path, encoding="utf-8", encoding_errors="ignore", dtype=str)
            meta.update(encoding="utf-8(ignore)", sep=",")
        # 单列且含制表符 → 重读（中文导出常见）
        if df.shape[1] == 1 and "\t" in str(df.columns[0]):
            df = pd.read_csv(path, sep="\t", encoding=meta.get("encoding", "utf-8-sig"), dtype=str)
            meta["sep"] = "\\t"
        return df, meta
    if suf in (".xlsx", ".xls"):
        try:
            df = pd.read_excel(path, sheet_name=(sheet if sheet is not None else 0), dtype=str)
        except Exception as e:
            raise RuntimeError(f"Excel 读取失败（工作表={sheet}）：{e}")
        meta.update(sheet=sheet if sheet is not None else 0)
        return df, meta
    if suf == ".parquet":
        return pd.read_parquet(path), meta
    if suf == ".json":
        try:
            df = pd.read_json(path)
        except Exception:
            df = pd.DataFrame(json.loads(path.read_text(encoding="utf-8")))
        return df, meta
    raise RuntimeError(f"不支持的文件类型：{suf}（支持 {', '.join(sorted(SUPPORTED_EXT))}）")


# ---------------------------------------------------------------- 列名映射

def _compact(s: str) -> str:
    return re.sub(r"[\s_\-]", "", str(s)).strip().lower()


def alias_map(tspec: dict) -> dict:
    """标准列 ← 外部列名（原样 + 紧凑两种写法都建键，便于匹配）"""
    m = {}
    for canon, names in (tspec.get("aliases") or {}).items():
        for k in [canon] + list(names or []):
            if k is None:
                continue
            m[str(k).strip().lower()] = canon
            m[_compact(k)] = canon
    for c in tspec.get("columns") or []:
        m.setdefault(str(c).lower(), c)
        m.setdefault(_compact(c), c)
    return m


def map_columns(df: pd.DataFrame, tspec: dict) -> tuple:
    """外部列名 → 标准列名；返回 (df, {原始列: 标准列}, 未识别列)"""
    amap = alias_map(tspec)
    ren, unknown, seen = {}, [], set()
    for c in df.columns:
        raw = str(c).replace("\ufeff", "").strip()
        std = amap.get(raw.lower()) or amap.get(_compact(raw))
        if not std:
            unknown.append(raw)
            continue
        if std in seen:      # 同名重复列（如两个"收盘"）→ 用第一列
            ren[c] = None
            continue
        seen.add(std)
        ren[c] = std
    df = df.rename(columns=ren)
    df = df.loc[:, [c for c in df.columns if c is not None]]
    return df, {k: v for k, v in ren.items() if v}, unknown


def detect_target(df: pd.DataFrame, spec: dict) -> tuple:
    """按列名命中率识别目标表 → (target_name, detail)"""
    best, best_score = None, -1
    detail = []
    for name, t in (spec.get("targets") or {}).items():
        mapped, _, _ = map_columns(df, t)
        req = [c for c in (t.get("required") or []) if c in mapped.columns]
        n_req = len(t.get("required") or [])
        n_col = sum(1 for c in (t.get("columns") or []) if c in mapped.columns)
        score = len(req) * 10 + n_col
        detail.append({"target": name, "label": t.get("label"), "req_hit": len(req),
                       "req_total": n_req, "col_hit": n_col, "score": score})
        if len(req) == n_req and n_col >= 3 and score > best_score:
            best, best_score = name, score
    detail.sort(key=lambda x: -x["score"])
    return best, {"candidates": detail}


# ---------------------------------------------------------------- 值规范化

_EX_ALIAS = {"SH": "SH", "SS": "SH", "XSHG": "SH", "SZ": "SZ", "XSHE": "SZ",
             "BJ": "BJ", "BSE": "BJ", "BJA": "BJ", "SHSE": "SH", "SZSE": "SZ"}


def norm_code(v):
    """任意写法 → '600519.SH' 后缀式（与库内一致）"""
    if v is None:
        return None
    s = str(v).strip().upper().replace(" ", "").replace('"', "")
    if not s or s in ("NAN", "NONE", "NAT", "-", "--"):
        return None
    if "." in s:
        a, b = s.split(".")[:2]
        if a.isdigit() and b in _EX_ALIAS:
            return f"{a.zfill(6)}.{_EX_ALIAS[b]}"
        if b.isdigit() and a in _EX_ALIAS:
            return f"{b.zfill(6)}.{_EX_ALIAS[a]}"
    m = re.match(r"^(SH|SZ|BJ)[.\-_]?(\d{6})$", s)
    if m:
        return f"{m.group(2)}.{_EX_ALIAS[m.group(1)]}"
    m = re.match(r"^(\d{6})$", s)
    if m:
        d = m.group(1)
        if d[0] in "69":
            return f"{d}.SH"
        if d[0] in "48":
            return f"{d}.BJ"
        return f"{d}.SZ"
    return None


def norm_date(v) -> str | None:
    """任意日期写法 → 'YYYY-MM-DD'"""
    if v is None:
        return None
    s = str(v).strip()
    if not s or s.upper() in ("NAN", "NONE", "NAT", "-", "--"):
        return None
    s = s.replace("/", "-").replace(".", "-")
    m = re.match(r"^(\d{4})-?(\d{2})-?(\d{2})", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.match(r"^(\d{4})(\d{2})$", s)      # 202603 → 月末近似
    if m:
        return f"{m.group(1)}-{m.group(2)}-28"
    m = re.match(r"^(\d{4})-?(\d{2})$", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-28"
    try:
        d = pd.to_datetime(s, errors="coerce")
        return None if pd.isna(d) else d.strftime("%Y-%m-%d")
    except Exception:
        return None


def norm_month(v) -> str | None:
    d = norm_date(v)
    return d[:7] if d else None


def to_num(series: pd.Series) -> pd.Series:
    """数值化：去 %、千分位逗号、单位后缀（万/亿），'--' → NaN"""
    if series is None:
        return series
    s = series.astype(str).str.strip()
    s = s.str.replace("%", "", regex=False).str.replace(",", "", regex=False)
    s = s.str.replace("−", "-", regex=False).str.replace("—", "", regex=False)
    s = s.replace({"": None, "--": None, "-": None, "nan": None, "None": None, "NAT": None})

    def one(x):
        if x is None:
            return None
        t = str(x).strip()
        mul = 1.0
        if t.endswith("亿"):
            mul, t = 1e8, t[:-1]
        elif t.endswith("万"):
            mul, t = 1e4, t[:-1]
        try:
            return float(t) * mul
        except Exception:
            return None

    return s.map(one).astype("float64")


def apply_unit(series: pd.Series, rule: str) -> tuple:
    """按库内口径换算（返回 series, 说明）。
       to_fraction：库内存小数（0.1354）—— 文件若是百分数(13.54) 自动 /100
       to_percent ：库内存百分数（0.25=0.25%）—— 文件若是小数(0.0025) 自动 ×100
    """
    v = to_num(series)
    val = v.dropna()
    note = None
    if val.empty or rule in (None, "", "as_is"):
        return v, note
    med = float(val.abs().median())
    if rule == "to_fraction" and med > 1.5:
        return v / 100.0, f"{series.name}: 百分数 {med:.2f} → 小数（/100）"
    if rule == "to_percent" and med < 0.02:
        return v * 100.0, f"{series.name}: 小数 {med:.4f} → 百分数（×100）"
    if rule == "fraction":
        return v / 100.0, None
    if rule == "percent":
        return v, None
    return v, note


def normalize(df: pd.DataFrame, tspec: dict, volume_unit: str = None) -> tuple:
    """代码/日期/数值/单位规范化 → (df, notes[])"""
    notes = []
    norm = tspec.get("normalize") or {}
    for col, mode in norm.items():
        if col not in df.columns:
            continue
        if mode == "ts_code":
            df[col] = df[col].map(norm_code)
        elif mode == "iso_date":
            df[col] = df[col].map(norm_date)
        elif mode == "month":
            df[col] = df[col].map(norm_month)
    for col, rule in (tspec.get("units") or {}).items():
        if col in df.columns:
            df[col], note = apply_unit(df[col], rule)
            if note:
                notes.append(note)
    # 成交量单位换算（手 → 股）
    vu = volume_unit or (tspec.get("defaults") or {}).get("volume_unit") or "as_is"
    if "volume" in df.columns and vu == "lot":
        df["volume"] = to_num(df["volume"]) * 100.0
        notes.append("volume: 手 → 股（×100）")
    # 其余非文本列数值化
    for c in df.columns:
        if c in TEXT_COLS or c in (tspec.get("normalize") or {}):
            continue
        if c in INT_COLS:
            df[c] = to_num(df[c]).fillna(0).astype("int64")
        else:
            df[c] = to_num(df[c])
    # 默认值补齐
    for k, v in (tspec.get("defaults") or {}).items():
        if k not in df.columns:
            df[k] = v
        else:
            df[k] = df[k].where(df[k].notna() & (df[k].astype(str) != "None"), v)
    return df, notes


# ---------------------------------------------------------------- 校验

def validate(df: pd.DataFrame, tspec: dict, mapped_unknown: list) -> dict:
    """校验 → {ok, errors[], warnings[]}"""
    errors, warns = [], []
    req = [c for c in (tspec.get("required") or []) if c not in df.columns]
    if req:
        errors.append("缺少必填列：" + "、".join(req))
        return {"ok": False, "errors": errors, "warnings": warns, "rows": len(df)}
    pk = [c for c in (tspec.get("primary_key") or []) if c in df.columns]
    if not pk:
        errors.append("主键列全部缺失（primary_key=" + str(tspec.get("primary_key")) + "）")
        return {"ok": False, "errors": errors, "warnings": warns, "rows": len(df)}
    before = len(df)
    df = df.dropna(subset=[c for c in pk if c in df.columns])
    dropped = before - len(df)
    if dropped:
        warns.append(f"主键为空的行已丢弃：{dropped}")
    if df.empty:
        errors.append("有效行数为 0")
    if mapped_unknown:
        warns.append("未识别列（已忽略）：" + "、".join(mapped_unknown[:12]) +
                     ("…" if len(mapped_unknown) > 12 else ""))
    # 数值合理性
    if "close" in df.columns:
        bad = int((df["close"].isna() | (df["close"] <= 0)).sum())
        if bad:
            warns.append(f"收盘价缺失/≤0 的行：{bad}")
    if {"high", "low"} <= set(df.columns):
        bad = int((df["high"] < df["low"]).sum())
        if bad:
            warns.append(f"最高价<最低价 的行：{bad}（疑似列错位，建议先核对）")
    # 重复行
    if len(pk) == len([c for c in (tspec.get("primary_key") or [])]):
        dup = int(df.duplicated(subset=pk).sum())
        if dup:
            warns.append(f"文件内主键重复 {dup} 行（入库按最后一条覆盖）")
    # 量纲自检：amount/volume 隐含均价异常 → 大概率「手 vs 股」选错
    if {"volume", "amount"} <= set(df.columns):
        try:
            _v, _a = to_num(df["volume"]), to_num(df["amount"])
            _m = (_v > 0) & (_a > 0)
            if _m.any():
                _px = float((_a[_m] / _v[_m]).median())
                if not (0.3 <= _px <= 5000):
                    warns.append(f"amount/volume 隐含均价 {_px:.4g} 元，量纲可疑"
                                 "（成交量单位用 --volume-unit lot 切换 手↔股）")
        except Exception:
            pass
    # 数据边界（AGENTS.md）：换手率 2019 前缺失
    if "turn" in df.columns and "date" in df.columns:
        try:
            pre19 = int((pd.to_datetime(df["date"], errors="coerce") < "2019-01-01").sum())
            if pre19 and df["turn"].notna().any():
                warns.append(f"含 2019 年前 {pre19} 行：换手类因子在该区间不可用（数据边界）")
        except Exception:
            pass
    return {"ok": not errors, "errors": errors, "warnings": warns, "rows": int(len(df)), "_df": df}


# ---------------------------------------------------------------- 入库

def _col_type(c: str) -> str:
    if c in TEXT_COLS:
        return "TEXT"
    if c in INT_COLS:
        return "INTEGER"
    return "REAL"


def ensure_table(con: sqlite3.Connection, tspec: dict):
    cols = [str(c) for c in tspec.get("columns") or []]
    pk = [str(c) for c in tspec.get("primary_key") or []]
    defs = []
    for c in cols:
        t = _col_type(c)
        defs.append(f"{c} {t}" + (" NOT NULL" if c in pk else ""))
    sql = f"CREATE TABLE IF NOT EXISTS {tspec['table']} ({', '.join(defs)}" + \
          (f", PRIMARY KEY ({', '.join(pk)})" if pk else "") + ")"
    con.execute(sql)


def _db_path(tspec: dict, db_dir: Path) -> Path:
    p = Path(str(tspec.get("db") or "import.db"))
    return p if p.is_absolute() else (Path(db_dir) / p)


def _refresh_bar_meta(con: sqlite3.Connection, df: pd.DataFrame):
    """导入后刷新 bar_meta（覆盖率/区间），避免增量管道以为没数据"""
    try:
        con.execute("""CREATE TABLE IF NOT EXISTS bar_meta (
            code TEXT NOT NULL, adjust TEXT NOT NULL, start_date TEXT, end_date TEXT,
            rows INTEGER, updated_at TEXT, PRIMARY KEY (code, adjust))""")
        rows = df.groupby(["code", "adjust"], dropna=False).agg(
            start_date=("date", "min"), end_date=("date", "max"), rows=("date", "size"))
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for (code, adj), r in rows.iterrows():
            con.execute("INSERT OR REPLACE INTO bar_meta VALUES (?,?,?,?,?,?)",
                        (code, adj, r["start_date"], r["end_date"], int(r["rows"]), ts))
    except Exception:
        pass


def apply_import(df: pd.DataFrame, tspec: dict, db_dir: Path, dry: bool = False) -> dict:
    """写入目标表（INSERT OR REPLACE 幂等）；dry=True 只统计不写"""
    db = _db_path(tspec, db_dir)
    cols = [str(c) for c in tspec.get("columns") or []]
    use = [c for c in cols if c in df.columns]
    pk = [c for c in (tspec.get("primary_key") or []) if c in df.columns]
    stat = {"db": str(db), "table": tspec["table"], "columns_used": use,
            "rows_in_file": int(len(df)), "rows_written": 0, "table_rows_before": None,
            "table_rows_after": None, "dry_run": bool(dry)}
    if dry:
        if db.exists():
            try:
                con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
                try:
                    stat["table_rows_before"] = con.execute(
                        f"SELECT COUNT(*) FROM {tspec['table']}").fetchone()[0]
                except Exception:
                    stat["table_rows_before"] = 0
                con.close()
            except Exception:
                pass
        stat["rows_written"] = int(len(df))
        return stat
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db), timeout=30)
    try:
        con.execute("PRAGMA busy_timeout=60000")
        ensure_table(con, tspec)
        try:
            stat["table_rows_before"] = con.execute(
                f"SELECT COUNT(*) FROM {tspec['table']}").fetchone()[0]
        except Exception:
            pass
        data = df[use].where(df[use].notna(), None)
        with con:
            con.executemany(
                f"INSERT OR REPLACE INTO {tspec['table']} ({', '.join(use)}) "
                f"VALUES ({', '.join(['?'] * len(use))})",
                list(data.itertuples(index=False, name=None)))
        stat["rows_written"] = int(len(data))
        stat["table_rows_after"] = con.execute(
            f"SELECT COUNT(*) FROM {tspec['table']}").fetchone()[0]
        if tspec["table"] == "daily_bar":
            _refresh_bar_meta(con, df)
            con.commit()
    finally:
        con.close()
    return stat


# ---------------------------------------------------------------- 单文件导入

def import_file(path: Path, target: str = None, db_dir: Path = None,
                sheet=None, encoding=None, volume_unit: str = None,
                dry: bool = True) -> dict:
    """导入单个文件 → 结果 dict（含 preview / 校验 / 入库统计）"""
    spec = load_spec()
    db_dir = Path(db_dir) if db_dir else CACHE_DIR
    res = {"file": str(path), "name": path.name, "ok": False, "target": None,
           "errors": [], "warnings": [], "notes": [], "stats": {}}
    try:
        df, meta = read_any(path, sheet=sheet, encoding=encoding)
    except Exception as e:
        res["errors"].append(f"读取失败：{e}")
        return res
    res["meta"] = meta
    res["raw"] = {"rows": int(len(df)), "cols": int(df.shape[1]),
                  "columns": [str(c) for c in list(df.columns)[:30]]}
    tname = target
    if not tname:
        tname, det = detect_target(df, spec)
        res["detect"] = det
    if not tname:
        res["errors"].append("无法识别目标表（列名与任何已知契约都不匹配）；请用 --target 指定")
        return res
    tspec = spec["targets"].get(tname)
    if not tspec:
        res["errors"].append(f"配置里没有目标表：{tname}")
        return res
    res["target"], res["label"] = tname, tspec.get("label")
    df, _, unknown = map_columns(df, tspec)
    try:
        df, notes = normalize(df, tspec, volume_unit=volume_unit)
        res["notes"] += notes
    except Exception as e:
        res["errors"].append(f"规范化失败：{e}")
        return res
    v = validate(df, tspec, unknown)
    res["errors"] += v["errors"]
    res["warnings"] += v["warnings"]
    df = v.pop("_df", df)
    res["rows"] = v.get("rows")
    if not v["ok"]:
        return res
    try:
        res["stats"] = apply_import(df, tspec, db_dir, dry=dry)
        res["preview"] = df.head(3).astype(object).where(df.head(3).notna(), None).to_dict("records")
        res["ok"] = True
    except Exception as e:
        res["errors"].append(f"入库失败：{e}")
    return res


def import_inbox(target: str = None, db_dir: Path = None, dry: bool = True,
                 volume_unit: str = None) -> dict:
    """扫描收件箱批量导入 → 汇总报告"""
    spec = load_spec()
    files = inbox_files()
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = {"ok": True, "ts": ts, "dry_run": bool(dry), "db_dir": str(Path(db_dir) if db_dir else CACHE_DIR),
           "inbox": str(inbox_path()), "n_files": len(files), "files": []}
    for f in files:
        r = import_file(Path(f["path"]), target=target, db_dir=db_dir, dry=dry,
                        volume_unit=volume_unit)
        r["size"] = f["size"]
        r["mtime"] = f["mtime"]
        out["files"].append(r)
    ok = [x for x in out["files"] if x["ok"]]
    out["n_ok"] = len(ok)
    out["rows_written"] = sum(int((x.get("stats") or {}).get("rows_written") or 0) for x in ok)
    out["targets_hit"] = sorted({x["target"] for x in ok if x.get("target")})
    out["next_steps"] = next_steps(out["targets_hit"])
    _write_report(out)
    return out


def _write_report(out: dict):
    try:
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        txt = json.dumps(out, ensure_ascii=False, default=str, indent=1)
        (REPORT_DIR / f"import_report_{out['ts']}.json").write_text(txt, encoding="utf-8")
        (REPORT_DIR / "import_last.json").write_text(txt, encoding="utf-8")
    except Exception as e:
        print(f"[import] 报告写入失败：{e}")


NEXT_STEPS_MAP = {
    "daily_bar": ["python data/build_daily_close_pivot.py   # 刷新因子面板价格底座",
                  "python data/build_factor_health.py         # 因子健康表"],
    "quality": ["python risk/beneish.py --scan               # 重算 Beneish",
                "python factors/fscore.py                     # 质量因子"],
    "finance_report": ["python strategy/base_pool.py          # 基础池 ROE 过滤"],
    "valuation": ["无需额外步骤：个股评级会自动读取本地估值"],
    "stock_basic": ["无需额外步骤：代码/名称/行业映射立即生效"],
    "hist_mv": ["python dev_auto.py                         # 回测宇宙切真实市值"],
}


def next_steps(targets: list) -> list:
    out = []
    for t in targets:
        out += NEXT_STEPS_MAP.get(t, [])
    return out


# ---------------------------------------------------------------- 状态

def status() -> dict:
    """各目标表当前覆盖情况（前端「外部文件导入」面板用数据）"""
    spec = load_spec()
    targets = []
    for name, t in (spec.get("targets") or {}).items():
        item = {"target": name, "label": t.get("label"), "db": t.get("db"), "table": t.get("table"),
                "required": t.get("required"), "columns": t.get("columns"),
                "effects": t.get("effects") or [], "source_hint": t.get("source_hint"),
                "exists": False, "rows": 0, "rows_desc": "—", "state": "未生成"}
        db = _db_path(t, CACHE_DIR)
        if db.exists() and db.stat().st_size > 0:
            try:
                con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
                try:
                    n = con.execute(f"SELECT COUNT(*) FROM {t['table']}").fetchone()[0]
                    item["rows"] = int(n)
                    item["exists"] = n > 0
                    item["state"] = "可用" if n > 0 else "空表"
                    # 覆盖度描述：按主键第一列去重数 + 区间
                    try:
                        if t["table"] == "daily_bar":
                            a, b, c = con.execute(
                                "SELECT MIN(date), MAX(date), COUNT(DISTINCT code) FROM daily_bar").fetchone()
                            item["rows_desc"] = f"{a} ~ {b} · {c} 只"
                        elif t["table"] == "quality":
                            a, b, c = con.execute(
                                "SELECT MIN(period), MAX(period), COUNT(DISTINCT period) FROM quality").fetchone()
                            item["rows_desc"] = f"{a} ~ {b} · {c} 期"
                        elif t["table"] == "finance_report":
                            a, b = con.execute("SELECT MIN(period), MAX(period) FROM finance_report").fetchone()
                            item["rows_desc"] = f"{a} ~ {b}"
                        elif t["table"] == "valuation":
                            a, b = con.execute("SELECT MIN(trade_date), MAX(trade_date) FROM valuation").fetchone()
                            item["rows_desc"] = f"{a} ~ {b}"
                        elif t["table"] == "stock_basic":
                            item["rows_desc"] = f"{n} 只"
                        elif t["table"] == "hist_mv":
                            a, b = con.execute("SELECT MIN(month), MAX(month) FROM hist_mv").fetchone()
                            item["rows_desc"] = f"{a} ~ {b}"
                    except Exception:
                        item["rows_desc"] = f"{n} 行"
                finally:
                    con.close()
            except Exception as e:
                item["state"] = "读取失败"
                item["error"] = str(e)[:120]
        targets.append(item)
    last = None
    lp = REPORT_DIR / "import_last.json"
    if lp.exists():
        try:
            last = json.loads(lp.read_text(encoding="utf-8"))
        except Exception:
            last = None
    return {"ok": True, "spec": spec.get("_src"), "inbox": str(inbox_path()),
            "cache_dir": str(CACHE_DIR), "supported_ext": sorted(SUPPORTED_EXT),
            "inbox_files": inbox_files(), "targets": targets, "last_report": last}


# ---------------------------------------------------------------- CLI

def _print(r: dict):
    flag = "✅" if r["ok"] else "❌"
    print(f"{flag} {r['name']} → {r.get('target') or '?'}（{r.get('label') or ''}）")
    if r.get("notes"):
        for n in r["notes"]:
            print(f"     · {n}")
    for w in r.get("warnings") or []:
        print(f"     ⚠ {w}")
    for e in r.get("errors") or []:
        print(f"     ✗ {e}")
    st = r.get("stats") or {}
    if st:
        print(f"     行数 {st.get('rows_in_file')} → 写入 {st.get('rows_written')}"
              f"（表内 {st.get('table_rows_before')} → {st.get('table_rows_after')}）"
              f"{'  [dry-run 未写库]' if st.get('dry_run') else ''}")


def main():
    ap = argparse.ArgumentParser(description="外部文件导入（csv/xlsx/parquet/json → 标准库表）")
    ap.add_argument("--file", action="append", default=[], help="待导入文件（可多次）")
    ap.add_argument("--inbox", action="store_true", help="导入收件箱内全部文件")
    ap.add_argument("--target", default=None, help="强制指定目标表（跳过自动识别）")
    ap.add_argument("--db-dir", default=None, help="目标库目录（默认缓存目录）")
    ap.add_argument("--sheet", default=None, help="Excel 工作表名/序号")
    ap.add_argument("--encoding", default=None, help="CSV 编码（默认自动嗅探）")
    ap.add_argument("--volume-unit", choices=["as_is", "lot"], default=None,
                    help="成交量单位：as_is 原样 / lot 手→股")
    ap.add_argument("--apply", action="store_true", help="真正写库（默认只预览）")
    ap.add_argument("--check", action="store_true", help="显式 dry-run（默认行为，等价于不加 --apply）")
    ap.add_argument("--status", action="store_true", help="查看各目标表覆盖情况")
    a = ap.parse_args()

    if a.status:
        s = status()
        print(f"契约：{s['spec']}\n缓存目录：{s['cache_dir']}\n收件箱：{s['inbox']}")
        for t in s["targets"]:
            print(f"  [{t['state']}] {t['target']:<15} {t['db']:<20} {t['rows_desc']}")
        for f in s["inbox_files"]:
            print(f"  📄 {f['name']}  {f['size']/1024:.1f}KB  {f['mtime']}")
        return

    if not a.file and not a.inbox:
        print("用法：--file <路径> 或 --inbox；加 --apply 才真正写库（默认预览）")
        return
    db_dir = Path(a.db_dir) if a.db_dir else None
    if a.inbox:
        out = import_inbox(target=a.target, db_dir=db_dir, dry=not a.apply,
                           volume_unit=a.volume_unit)
        print(f"收件箱 {out['inbox']}：{out['n_files']} 个文件"
              f"{'（dry-run）' if out['dry_run'] else '（写入）'}")
        for r in out["files"]:
            _print(r)
        print(f"合计写入 {out['rows_written']} 行；命中目标表：{out['targets_hit'] or '无'}")
        if out["next_steps"]:
            print("后续步骤：")
            for s in out["next_steps"]:
                print("  " + s)
        return
    for f in a.file:
        r = import_file(Path(f), target=a.target, db_dir=db_dir, sheet=a.sheet,
                        encoding=a.encoding, volume_unit=a.volume_unit, dry=not a.apply)
        _print(r)
        if r.get("stats"):
            print(f"     → {r['stats'].get('db')}#{r['stats'].get('table')}")


if __name__ == "__main__":
    main()
