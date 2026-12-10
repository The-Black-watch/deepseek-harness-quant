# -*- coding: utf-8 -*-
"""决策台内部服务：绑定 127.0.0.1:端口，由 nginx 反向代理对外。"""
import os, sys
from pathlib import Path
from http.server import ThreadingHTTPServer
BASE = Path(__file__).resolve().parent
# 默认演示数据目录；已显式指定（测试隔离 / 生产真实数据目录）时不覆盖
os.environ.setdefault("LWQUANT_CACHE_DIR", str(BASE / "data" / "demo"))
sys.path.insert(0, str(BASE)); sys.path.insert(0, str(BASE / "deck"))
from deck.deck_server import Handler
port = int(sys.argv[1]) if len(sys.argv) > 1 else 8787
srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
print(f"deck inner on 127.0.0.1:{port}", flush=True)
srv.serve_forever()
