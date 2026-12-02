"""Document-specific HTTP routes, kept separate from ledger routes."""
import sqlite3
import urllib.parse

import dashboard_documents as documents


class DocumentRoutes:
    def handle_document_route(self, method):
        route = self.route()
        library = route.path.startswith("/api/reader/document")
        base = "/api/reader/document" if library else "/api/patents/document"
        if route.path != base and not route.path.startswith(base + "/"):
            return False
        if method != 'GET' or route.path != base + '/file':
            self.json_response({'error':'离线版 PDF 请在专利的文件页签上传和预览。'}, 410)
            return True
        try:
            query = urllib.parse.parse_qs(route.query)
            patent_id = int(query.get("id", ["0"])[0])
            if patent_id <= 0:
                raise ValueError("请选择专利。")
            data, content_type, name = documents.document_file(patent_id, None, query.get("v", [None])[0], library)
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Disposition", "inline; filename*=UTF-8''" + urllib.parse.quote(name))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)
        except FileNotFoundError as exc:
            self.json_response({"error": str(exc)}, 404)
        except (ValueError, TypeError, KeyError) as exc:
            self.json_response({"error": str(exc)}, 400)
        except sqlite3.IntegrityError:
            self.json_response({"error": "关联专利已变更，请刷新后重试。"}, 409)
        except (BrokenPipeError, ConnectionResetError):
            return True
        except OSError:
            self.json_response({"error": "无法读写专利文件，请检查 data 目录权限。"}, 500)
        return True
