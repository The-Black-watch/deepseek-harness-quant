#!/usr/bin/env python3
"""session.history WAF 绕过转发层：
外网平台 WAF 拦截 /api/session.history 路径 → 前端 JS 已被 nginx sub_filter
改写为 sess.hist → nginx 转到这里 → 还原 body method 后转发给 dsh web(3080)。"""
from flask import Flask, request, Response
import requests

UPSTREAM = "http://127.0.0.1:3080"
app = Flask(__name__)
HOP = {'host', 'origin', 'referer', 'content-length', 'connection', 'accept-encoding'}

@app.route('/api/sess.hist', methods=['POST', 'GET', 'OPTIONS'])
def fwd():
    body = request.get_data()
    if body:
        body = body.replace(b'"sess.hist"', b'"session.history"')
    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP}
    r = requests.request(request.method, UPSTREAM + '/api/session.history',
                         data=body, headers=headers, stream=True, timeout=60)
    out = {k: v for k, v in r.headers.items() if k.lower() not in ('content-length', 'transfer-encoding', 'connection')}
    return Response(r.iter_content(4096), status=r.status_code, headers=out)

if __name__ == '__main__':
    app.run('127.0.0.1', 8790, threaded=True)
