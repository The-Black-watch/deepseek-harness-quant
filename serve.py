# -*- coding: utf-8 -*-
"""发布入口：把量化决策台作为单端口 HTTP 服务启动。
绑定 0.0.0.0，监听环境变量 PORT（发布平台要求），未设置时默认 8787。
数据使用仓库自带演示数据（data/demo）。"""
import os
import sys
from pathlib import Path
from http.server import ThreadingHTTPServer

BASE = Path(__file__).resolve().parent
os.environ["LWQUANT_CACHE_DIR"] = str(BASE / "data" / "demo")
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "deck"))

from deck.deck_server import Handler

port = int(os.environ.get("PORT", "8787"))
srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
print(f"QuantDeck serving on 0.0.0.0:{port}", flush=True)
srv.serve_forever()
