"""Local HTTP request dispatch and response helpers."""
from __future__ import annotations

import json
import mimetypes
import os
import shutil
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler

import patent_dashboard.config as settings
from patent_dashboard.web import ledger
from patent_dashboard.web.backup import data_version, guard_api
from patent_dashboard.web.documents import DocumentRoutes
from patent_dashboard.web.families import handle_family
from patent_dashboard.web.files import handle_files
from patent_dashboard.web.reader import ReaderRoutes


class PatentHandler(ReaderRoutes, DocumentRoutes, BaseHTTPRequestHandler):
    server_version = "LocalPatentDashboard/1.0"

    def log_message(self, _format, *_args):
        return

    def json_response(self, payload, status=200):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def bytes_response(self, data: bytes, content_type: str, file_name: str):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{urllib.parse.quote(file_name)}")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def file_response(self, stream, content_type, file_name, *, preview=False):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(os.fstat(stream.fileno()).st_size))
        disposition = 'inline' if preview else 'attachment'
        self.send_header("Content-Disposition", f"{disposition}; filename*=UTF-8''{urllib.parse.quote(file_name)}")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        shutil.copyfileobj(stream, self.wfile)

    def read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length < 0 or length > 5 * 1024 * 1024:
            raise ValueError("请求内容过大。")
        payload = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        if not isinstance(payload, dict):
            raise ValueError("请求内容必须是 JSON 对象。")
        return payload

    def route(self):
        return urllib.parse.urlsplit(self.path)

    def dispatch_document_routes(self, method):
        # Check the specialized endpoints before the ledger and static pages.
        if method in ("GET", "POST") and handle_family(self, method):
            return True
        if method in ("GET", "POST", "DELETE") and handle_files(self, method):
            return True
        if self.handle_reader_route(method):
            return True
        return method != "PUT" and self.handle_document_route(method)

    @guard_api
    def do_GET(self):
        if self.dispatch_document_routes("GET"):
            return
        route = self.route()
        if route.path == "/health":
            return self.json_response({"ok": True, "mode": "local", "database": settings.DB_PATH.name,
                                       "instance": getattr(self.server, "instance_key", None)})
        if ledger.read_ledger(self, route):
            return
        if route.path.startswith("/api/"):
            return self.json_response({"error": "接口不存在。"}, 404)
        self.send_static(route.path)

    @guard_api
    def do_POST(self):
        if self.dispatch_document_routes("POST"):
            return
        route = self.route()
        if route.path == "/api/shutdown":
            self.json_response({"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        ledger.create_ledger_record(self, route)

    @guard_api
    def do_PUT(self):
        if not self.dispatch_document_routes("PUT"):
            ledger.update_patent(self, self.route())

    @guard_api
    def do_PATCH(self):
        if not self.dispatch_document_routes("PATCH"):
            ledger.update_fee(self, self.route())

    @guard_api
    def do_DELETE(self):
        if not self.dispatch_document_routes("DELETE"):
            ledger.delete_ledger_records(self, self.route())

    def send_static(self, request_path):
        name = "library.html" if request_path in {"", "/"} else request_path.lstrip("/")
        path = (settings.STATIC_DIR / name).resolve()
        if settings.STATIC_DIR.resolve() not in path.parents and path != settings.STATIC_DIR.resolve():
            return self.json_response({"error": "文件不存在。"}, 404)
        if not path.exists() or not path.is_file():
            path = settings.STATIC_DIR / "index.html"
        data = path.read_bytes()
        if path.suffix == ".html":
            data = data.replace(b'content="__PATENT_DATA_VERSION__"', b'content="' + data_version().encode('ascii') + b'"')
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", content_type + ("; charset=utf-8" if content_type.startswith("text/") else ""))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)
