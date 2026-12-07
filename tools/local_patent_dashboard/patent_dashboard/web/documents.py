"""Document-specific HTTP routes, kept separate from ledger routes."""
import sqlite3
import urllib.parse

from patent_dashboard.documents import legacy_pdf as documents, storage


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
            with storage.FILE_LOCK:
                _, _, record = documents.inspect_document(patent_id, library)
                if not record:
                    raise FileNotFoundError("尚未上传 PDF。")
                path = documents.managed_path(record["object_path"])
                version = query.get("v", [None])[0]
                if version and version != path.parent.name:
                    raise FileNotFoundError("文件版本已更新，请刷新。")
                stream = path.open('rb')
            with stream:
                self.file_response(stream, "application/pdf", record["file_name"], preview=True)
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
