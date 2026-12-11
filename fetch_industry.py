# -*- coding: utf-8 -*-
"""fetch_industry.py — 拉取新浪行业分类并灌入 stock_basic.industry

数据源：新浪行业板块（newSinaHy.php）+ 分页成分接口
写入：data/demo/stock_basic.db 的 industry 列（标准后缀式代码 600059.SH）
用法：python3 fetch_industry.py [--retry]
"""
import requests, json, re, sqlite3, time, sys, socket

socket.setdefaulttimeout(20)
HDR = {"Referer": "https://finance.sina.com.cn", "User-Agent": "Mozilla/5.0"}
DB = "data/demo/stock_basic.db"


def industry_list():
    r = requests.get("https://vip.stock.finance.sina.com.cn/q/view/newSinaHy.php",
                     headers=HDR, timeout=20)
    r.encoding = "gbk"
    out = {}
    for m in re.finditer(r'"(new_\w+)":"([^"]+)"', r.text):
        node, body = m.group(1), m.group(2)
        parts = body.split(",")
        if len(parts) >= 3:
            out[node] = parts[1]  # node -> 行业名
    return out


def cons_of_node(node):
    """拉一个板块的全部成分（分页）。"""
    stocks = []
    page = 1
    while True:
        url = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
               f"Market_Center.getHQNodeData?page={page}&num=100&sort=changepercent&asc=0&node={node}")
        try:
            r = requests.get(url, headers=HDR, timeout=20)
            arr = json.loads(r.text) if r.text.strip() else []
        except Exception:
            arr = []
        if not arr:
            break
        for s in arr:
            sym = s.get("code", "")
            mk = s.get("symbol", "")[:2]  # sh/sz
            if sym and mk in ("sh", "sz"):
                suffix = "SH" if mk == "sh" else "SZ"
                stocks.append(f"{sym}.{suffix}")
        if len(arr) < 100:
            break
        page += 1
        time.sleep(0.5)
    return stocks


def main():
    inds = industry_list()
    print(f"新浪行业数: {len(inds)}")
    con = sqlite3.connect(DB)
    total_filled = 0
    fail = []
    for i, (node, name) in enumerate(inds.items()):
        stocks = cons_of_node(node)
        if not stocks:
            fail.append((node, name))
            continue
        cur = con.executemany(
            "UPDATE stock_basic SET industry=? WHERE code=?",
            [(name, c) for c in stocks])
        total_filled += len(stocks)
        print(f"[{i+1}/{len(inds)}] {name:<10} {len(stocks)} 只")
        time.sleep(0.6)
    con.commit()
    n_ind = con.execute("SELECT COUNT(*) FROM stock_basic WHERE industry IS NOT NULL AND industry!=''").fetchone()[0]
    total = con.execute("SELECT COUNT(*) FROM stock_basic").fetchone()[0]
    con.close()
    print(f"\n完成: 灌入 {total_filled} 次更新, industry 非空 {n_ind}/{total}")
    if fail:
        print("失败行业:", fail)
        open("output/fetch_industry_failed.json", "w").write(json.dumps(fail, ensure_ascii=False))


if __name__ == "__main__":
    main()
