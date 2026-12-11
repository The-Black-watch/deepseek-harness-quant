#!/usr/bin/env python3
"""activate_harness.py — HARNESS 根会话自动激活（牛散对话依赖根 agent）

问题：HARNESS web 重启后 agents.roots() 为空（内存态，不自动恢复持久会话），
  牛散子代理必须挂在根 agent 下 → /quant/niu/chat 报「牛散子代理创建失败」。
方案：用 headless 浏览器打开一次 HARNESS 首页（前端自动创建根会话），
  直到 /quant/agents 返回 rootIds 非空为止。

用法：
  python3 scripts/activate_harness.py            # 默认 3080
  python3 scripts/activate_harness.py --port 3080 --timeout 60
退出码：0 = 已激活（rootIds 非空）；1 = 超时失败
"""
import argparse
import json
import sys
import time
import urllib.request


def root_ids(port):
    try:
        r = urllib.request.urlopen(f"http://127.0.0.1:{port}/quant/agents", timeout=5)
        return json.loads(r.read().decode()).get("rootIds") or []
    except Exception:
        return []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=3080)
    ap.add_argument("--timeout", type=int, default=60)
    a = ap.parse_args()

    if root_ids(a.port):
        print(f"已激活（rootIds 非空），无需处理")
        return 0

    from playwright.sync_api import sync_playwright
    deadline = time.time() + a.timeout
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, args=["--no-sandbox"])
        pg = b.new_page()
        pg.goto(f"http://127.0.0.1:{a.port}/", timeout=30000)
        while time.time() < deadline:
            pg.wait_for_timeout(3000)
            ids = root_ids(a.port)
            if ids:
                print(f"激活成功：rootIds = {ids}")
                b.close()
                return 0
        b.close()
    print(f"超时（{a.timeout}s）未激活：HARNESS 页面未创建根会话")
    return 1


if __name__ == "__main__":
    sys.exit(main())
