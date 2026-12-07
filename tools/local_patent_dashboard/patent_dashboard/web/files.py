"""HTTP endpoints for file search, browsing and transfer."""
import shutil
import sqlite3
import tempfile
import urllib.parse
from contextlib import ExitStack, closing

from patent_dashboard.database import connect, family_exists
from patent_dashboard.documents import legacy_pdf as docs, storage
from patent_dashboard.families import preserve_family_archive
from patent_dashboard.documents.relocation import relocate
from patent_dashboard.documents.catalog import (
    FAMILY_SECTIONS, SECTIONS, add_entry, catalog, entries, family_file_root, listing, resolve,
)


MAX_ATTACHMENT_SIZE = 50 * 1024 * 1024


def stage_upload(source, size, staged):
    if not 0 <= size <= MAX_ATTACHMENT_SIZE:
        raise ValueError('单个附件最大 50 MB。')
    remaining = size
    while remaining:
        chunk = source.read(min(remaining, 1024 * 1024))
        if not chunk:
            raise ValueError('上传中断。')
        staged.write(chunk)
        remaining -= len(chunk)
    staged.seek(0)


def handle_files(handler, method):
    route = handler.route()
    if route.path != '/api/files':
        return False
    query = dict(urllib.parse.parse_qsl(route.query))
    try:
        origin = handler.headers.get('Origin')
        if method != 'GET' and origin and urllib.parse.urlsplit(origin).netloc != handler.headers.get('Host'):
            raise ValueError('请从本机看板执行文件操作。')
        catalog_request = method == 'GET' and query.get('action') == 'catalog'
        family = query.get('family')
        record_id = 0
        if not catalog_request and family is None:
            value = query.get('id', '')
            if not value.isascii() or not value.isdigit() or len(value) > 18 or int(value) < 1:
                raise ValueError('请选择专利目录。')
            record_id = int(value)
        library = query.get('scope') == 'library'
        relative = query.get('path', '')
        action = query.get('action', '')
        section = relative.partition('/')[0]
        if method=='POST' and action=='relocate':
            owner = ('family',family) if family is not None else ('library' if library else 'ledger',record_id)
            handler.json_response(relocate(owner,relative,handler.read_json()))
            return True
        if family is not None:
            family_home = not relative and method == 'GET' and not action
            if not family_home and (section not in FAMILY_SECTIONS or action not in ('preview','download','upload','mkdir','')):
                raise ValueError('请选择有效的家族资料类别。')
            if method=='DELETE' and relative==section:
                raise ValueError('请选择要删除的家族文件。')
        with ExitStack() as files:
            upload = None
            download = None
            if method == 'POST' and action == 'upload':
                upload = files.enter_context(tempfile.TemporaryFile())
                stage_upload(handler.rfile, int(handler.headers['Content-Length']), upload)
            if catalog_request:
                handler.json_response(catalog(query.get('q', '').strip(), query.get('within')))
                return True
            with storage.FILE_LOCK:
                if family is not None:
                    conn = files.enter_context(closing(connect()))
                    files.enter_context(conn)
                    if method == 'POST':
                        conn.execute('BEGIN IMMEDIATE')
                    if not family_exists(conn, family):
                        raise FileNotFoundError('专利家族不存在。')
                    root = family_file_root(family, conn)
                if method == 'GET' and not action:
                    search = query.get('q', '').strip()
                    if family is None:
                        response = listing(record_id, library, relative, search)
                    elif family_home:
                        response = {'items':[{'folder':True, 'path':name, 'name':name, 'standard':True} for name in FAMILY_SECTIONS]}
                    else:
                        response = {'items':entries(root,resolve(root,relative),search)}
                else:
                    if family is None:
                        root, _, record = docs.inspect_document(record_id, library)
                    else:
                        record = None
                    path = resolve(root, relative)
                    if method == 'GET' and action in ('download','preview') and relative:
                        types = {'.pdf':'application/pdf','.jpg':'image/jpeg','.jpeg':'image/jpeg','.png':'image/png','.txt':'text/plain; charset=utf-8'}
                        mime = types.get(path.suffix.lower()) if action == 'preview' else 'application/octet-stream'
                        if not mime:
                            raise ValueError('此格式可下载后打开。')
                        download = files.enter_context(path.open('rb'))
                    elif method == 'POST' and action in ('mkdir', 'upload'):
                        dest = resolve(root, '/'.join(filter(None, (relative, storage.safe_name(query.get('name',''))))))
                        if not relative or relative in SECTIONS:
                            path.mkdir(parents=True, exist_ok=True)
                        if upload and relative in ('前案', '一年期定稿') and dest.suffix.lower() not in ('.doc','.docx'):
                            raise ValueError('前案与定稿请上传 Word 文档。')
                        if upload and section in ('公开版','授权版') and dest.suffix.lower() != '.pdf':
                            raise ValueError('公开版和授权版请上传 PDF。')
                        if family is not None:
                            preserve_family_archive(conn, family, writing=True)
                        add_entry(dest, upload)
                        if family is not None:
                            conn.commit()
                    elif method == 'DELETE' and action == 'original' and not relative:
                        if not record or docs.managed_path(record['object_path']).parent.name != query.get('version'):
                            raise ValueError('原文版本已变更，请刷新后再删除。')
                        docs.delete_document(record_id, library)
                    elif method == 'DELETE' and relative:
                        if path.is_dir():
                            shutil.rmtree(path)
                        else:
                            path.unlink()
                        storage.prune(path.parent)
                    else:
                        raise ValueError('无效的文件操作。')
                    while relative and relative not in SECTIONS and not resolve(root, relative).is_dir():
                        relative = relative.rpartition('/')[0]
                    response = {'path':relative}
            if download is not None:
                handler.file_response(download, mime, path.name, preview=action=='preview')
                return True
        handler.json_response(response)
    except (BrokenPipeError, ConnectionResetError):
        return True
    except FileNotFoundError:
        handler.json_response({'error':'文件、目录或专利已不存在。'}, 404)
    except FileExistsError:
        handler.json_response({'error':'名称已存在。'}, 409)
    except (ValueError, TypeError, KeyError, OSError, sqlite3.Error) as exc:
        handler.json_response({'error':str(exc)}, 400)
    return True
