# -*- coding: utf-8 -*-
"""生成 policy/epu.db + macro.db（免费数据源）：
- EPU：FRED CHNMAINLANDEPU（中国经济政策不确定性月度指数，公开免费）
- 社融：akshare macro_china_shrzgm（央行社会融资规模增量，月更）
- 国债：akshare bond_zh_us_rate（中债 2年/10年 到期收益率，日更）
表结构与 factors/policy/policy_score.py 期望一致：
  epu_monthly(month, epu)  month='YYYY-MM'
  social_finance(month, sf_increment)  month='YYYYMM'
  bond_yield(date, y10, y2)
"""
import os, sqlite3, datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(k, None)

CACHE = BASE / "data" / "cache"
POLICY = CACHE / "policy"
POLICY.mkdir(parents=True, exist_ok=True)

# ── 1) EPU（FRED 公开 CSV）──
import urllib.request
import pandas as pd
try:
    url = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=CHNMAINLANDEPU"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    raw = pd.read_csv(urllib.request.urlopen(req, timeout=60))
    raw.columns = ["month", "epu"]
    raw = raw.dropna()
    raw["month"] = pd.to_datetime(raw["month"]).dt.strftime("%Y-%m")
    con = sqlite3.connect(str(POLICY / "epu.db"))
    con.execute("CREATE TABLE IF NOT EXISTS epu_monthly (month TEXT PRIMARY KEY, epu REAL)")
    con.executemany("INSERT OR REPLACE INTO epu_monthly VALUES (?,?)",
                    list(raw[["month", "epu"]].itertuples(index=False, name=None)))
    con.commit()
    n = con.execute("SELECT COUNT(*), MAX(month) FROM epu_monthly").fetchone()
    con.close()
    print(f"EPU: {n[0]} 个月，最新 {n[1]}")
except Exception as e:
    print("EPU FAIL:", repr(e)[:150])

# ── 2) 社融 + 国债 → macro.db ──
import akshare as ak
con = sqlite3.connect(str(CACHE / "macro.db"))
con.execute("CREATE TABLE IF NOT EXISTS social_finance (month TEXT PRIMARY KEY, sf_increment REAL)")
con.execute("CREATE TABLE IF NOT EXISTS bond_yield (date TEXT PRIMARY KEY, y10 REAL, y2 REAL)")
try:
    sf = ak.macro_china_shrzgm()
    sf = sf[["月份", "社会融资规模增量"]].dropna()
    sf.columns = ["month", "sf_increment"]
    con.executemany("INSERT OR REPLACE INTO social_finance VALUES (?,?)",
                    [(str(int(r.month)), float(r.sf_increment)) for r in sf.itertuples(index=False)])
    con.commit()
    n = con.execute("SELECT COUNT(*), MAX(month) FROM social_finance").fetchone()
    print(f"社融: {n[0]} 个月，最新 {n[1]}")
except Exception as e:
    print("社融 FAIL:", repr(e)[:150])
try:
    by = ak.bond_zh_us_rate()
    by = by[["日期", "中国国债收益率10年", "中国国债收益率2年"]].dropna()
    by.columns = ["date", "y10", "y2"]
    by["date"] = pd.to_datetime(by["date"]).dt.strftime("%Y-%m-%d")
    con.executemany("INSERT OR REPLACE INTO bond_yield VALUES (?,?,?)",
                    list(by[["date", "y10", "y2"]].itertuples(index=False, name=None)))
    con.commit()
    n = con.execute("SELECT COUNT(*), MAX(date) FROM bond_yield").fetchone()
    print(f"国债: {n[0]} 天，最新 {n[1]}")
except Exception as e:
    print("国债 FAIL:", repr(e)[:150])
con.close()
print("policy/macro 库完成")
