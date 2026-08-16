#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""系统入口: 终端执行  python3 app.py  后, 浏览器打开 http://localhost:8000

模块化说明:
    modules/ 目录下每个 .py 文件 = 一个功能模块。
    模块里定义 routes = [(方法, 路径, 处理函数), ...] 即可自动注册,
    新增功能只需在 modules/ 下新建一个文件 + 一个模板, 无需改动本文件。
"""
import importlib
import pkgutil
import re
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import db
import seed
from templating import render_page
import backup

HOST = "0.0.0.0"
PORT_START = 8000


def parse_multipart(body, content_type):
    """解析 multipart/form-data (文件上传), 返回 {字段名: 值或{'filename','content'}}"""
    m = re.search(r"boundary=([^;]+)", content_type)
    if not m:
        return {}
    boundary = m.group(1).strip().strip('"').encode()
    parts = {}
    for chunk in body.split(b"--" + boundary):
        chunk = chunk.strip(b"\r\n")
        if not chunk or chunk == b"--":
            continue
        header_blob, sep, content = chunk.partition(b"\r\n\r\n")
        if not sep:
            continue
        name = filename = None
        for line in header_blob.split(b"\r\n"):
            low = line.decode("utf-8", "replace").lower()
            if low.startswith("content-disposition:"):
                for seg in low[len("content-disposition:"):].split(";"):
                    seg = seg.strip()
                    if seg.startswith("name="):
                        name = seg[5:].strip('"')
                    elif seg.startswith("filename="):
                        filename = seg[9:].strip('"')
        if name is None:
            continue
        if filename is not None:
            parts[name] = {"filename": filename, "content": content}
        else:
            parts[name] = content.decode("utf-8", "replace")
    return parts


def _load_routes():
    routes = []
    for m in pkgutil.iter_modules(importlib.import_module("modules").__path__):
        mod = importlib.import_module(f"modules.{m.name}")
        routes.extend(getattr(mod, "routes", []))
    return routes


ROUTES = _load_routes()


class Handler(BaseHTTPRequestHandler):
    server_version = "SCRMPrototype/0.1"

    def log_message(self, fmt, *args):
        pass  # 关闭访问日志

    def _serve(self, method):
        try:
            parsed = urlparse(self.path)
            path, query_raw = parsed.path, parsed.query
            query = {k: v[0] for k, v in parse_qs(query_raw).items()}
            form = {}
            if method == "POST":
                try:
                    ctype = self.headers.get("Content-Type", "")
                    length = int(self.headers.get("Content-Length", 0) or 0)
                    body = self.rfile.read(length)
                    if ctype.startswith("multipart/form-data"):
                        form = parse_multipart(body, ctype)
                    else:
                        form = {k: v[0] for k, v in parse_qs(body.decode("utf-8", "replace")).items()}
                except Exception:
                    form = {}
            for m, p, fn in ROUTES:
                if m == method and p == path:
                    try:
                        result = fn(form, query)
                    except Exception as e:
                        traceback.print_exc()
                        result = ("error.html", {"error": str(e)}, "出错了", "home")
                    self._respond(result)
                    return
            self._send_404()
        except Exception:
            # 任何意外错误都不能让页面"打不开", 返回友好提示
            traceback.print_exc()
            try:
                body = (
                    "<!DOCTYPE html><html lang='zh-CN'><meta charset='utf-8'>"
                    "<body style='font-family:sans-serif;text-align:center;padding:60px'>"
                    "<h2>😥 页面出错了</h2><p>请返回工作台重新进入。</p>"
                    "<p><a href='/'>返回工作台</a></p></body></html>"
                ).encode("utf-8")
                self.send_response(500)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception:
                pass

    def _send_404(self):
        body = (
            "<!DOCTYPE html><html lang='zh-CN'><meta charset='utf-8'>"
            "<body style='font-family:sans-serif;text-align:center;padding:60px'>"
            "<h2>😥 页面不存在 (404)</h2><p>这个地址不对。请从上方导航菜单进入：</p>"
            "<p><a href='/'>工作台</a> · <a href='/customers'>客户</a> · <a href='/orders'>订单</a> · "
            "<a href='/inventory'>库存</a> · <a href='/delivery'>交货</a> · <a href='/procurement'>采购/缺料</a></p>"
            "</body></html>"
        ).encode("utf-8")
        self.send_response(404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _respond(self, result):
        if result[0] == "redirect":
            self.send_response(302)
            self.send_header("Location", result[1])
            self.end_headers()
            return
        template, ctx, title, nav = result
        html = render_page(template, ctx, title, nav)
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._serve("GET")

    def do_POST(self):
        self._serve("POST")


def main():
    db.init_db()
    seed.seed_if_empty()
    backup.start_backup_watcher()          # 运行期间每小时检查, 满 3 天自动备份
    bk = backup.auto_backup_if_due()       # 启动时检查: 距上次备份满 3 天则自动备份
    if bk:
        print(f"📦 自动备份完成: {bk['filename']}（{bk['time']}，{bk['size_f']}）→ 已记录到 backups/备份说明.md")
    for port in range(PORT_START, PORT_START + 10):
        try:
            httpd = ThreadingHTTPServer((HOST, port), Handler)
            break
        except OSError:
            continue
    else:
        print("端口 8000-8009 都被占用, 请关闭占用程序后重试。")
        return
    print("=" * 56)
    print("  订单库存系统已启动")
    print(f"  本机打开   : http://localhost:{port}")
    print(f"  手机访问   : http://<本机局域网IP>:{port}  (需同一WiFi)")
    print("  停止系统   : 按 Ctrl + C (数据不会丢失)")
    print("=" * 56)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n系统已停止。数据保存在 data/scrm.db, 不会丢失。")


if __name__ == "__main__":
    main()
