"""Search and manage user files beside a patent's managed reading document."""
import hashlib
import os
import shutil
import tempfile
import urllib.parse
from contextlib import ExitStack, closing

import dashboard_config as settings
import dashboard_documents as docs
import dashboard_storage as storage
from dashboard_database import connect, family_catalog, family_exists, family_members


FAMILY_SECTIONS = ('公开版','授权版','年费')
MEMBER_SECTIONS = ('一年期定稿','前案','审查','其他资料')
SECTIONS = (*MEMBER_SECTIONS, *FAMILY_SECTIONS)


def family_file_root(number, conn):
    row = conn.execute('SELECT storage_key FROM family_file_keys WHERE number=?', (number,)).fetchone()
    key = row[0] if row else hashlib.sha256(number.encode('utf-8')).hexdigest()
    return storage.child(storage.child(settings.DATA_DIR.resolve(), 'families'), key)


def resolve(root, relative):
    path = root
    for name in relative.split('/') if relative else []:
        if name.casefold() == '_原文':
            raise ValueError('专利原文请通过阅读面板管理。')
        path = storage.child(path, name)
    return path


def entries(root, directory, search, recursive=False):
    result = []
    if not directory.exists():
        return result
    pending = [directory]
    while pending:
        for path in pending.pop().iterdir():
            if path.name.startswith('.') or path.name == '_原文':
                continue
            try:
                storage.child(path.parent, path.name)
            except ValueError:
                continue
            folder = path.is_dir()
            if folder and (search or recursive):
                pending.append(path)
            if search.casefold() in path.name.casefold():
                result.append({'name':path.name, 'path':path.relative_to(root).as_posix(),
                               'folder':folder, 'size':0 if folder else path.stat().st_size})
    return sorted(result, key=lambda entry: (not entry['folder'], entry['path'].casefold()))


def inspect(record_id, library):
    record = docs.document_record(record_id, library)
    table = 'reading_items' if library else 'patents'
    with closing(connect()) as conn:
        row = conn.execute(f'SELECT title,folder_name FROM {table} WHERE id=?', (record_id,)).fetchone()
    return storage.child(storage.documents_dir(), row['folder_name']), row['title'], record


def listing(record_id, library, relative, search):
    root, title, record = inspect(record_id, library)
    directory = resolve(root, relative)
    # A fee folder is virtual until the first receipt is uploaded.
    if relative not in SECTIONS and relative and not directory.is_dir():
        raise FileNotFoundError('目录已回收。')
    items = entries(root, directory, search)
    if not relative and not search:
        physical = {entry['name']: entry for entry in items if entry['folder']}
        items = [dict(physical.get(name, {'name':name, 'path':name, 'folder':True}), standard=True)
                 for name in MEMBER_SECTIONS] + [entry for entry in items if not entry['folder'] or entry['name'] not in MEMBER_SECTIONS]
    if not relative and record and search.casefold() in record['file_name'].casefold():
        items.insert(0, {'name':record['file_name'], 'original':True, 'version':docs.managed_path(record['object_path']).parent.name, 'size':record['size'], 'path':''})
    return {'folder':root.name, 'title':title, 'items':items}


def catalog(search, within=None):
    """Search both family and member folders, including files added outside the app."""
    items = []
    needle = search.casefold()
    with closing(connect()) as conn:
        membership = {(m['scope'],m['id']) for m in family_members(conn, within)} if within else None
        for table, docs_table, scope in [('reading_items','reading_documents','library'), ('patents','patent_documents','ledger')]:
            rows = conn.execute(f"""SELECT p.id,p.title,p.publication_number,p.folder_name,p.tags,d.file_name
                FROM {table} p LEFT JOIN {docs_table} d ON p.id=d.patent_id ORDER BY p.id DESC""")
            for row in rows:
                if membership is not None and (scope,row['id']) not in membership:
                    continue
                folder = row['folder_name']
                label = folder or row['publication_number'] or row['title']
                record = {'id':row['id'], 'scope':scope, 'title':row['title'], 'number':label}
                if not search or any(needle in (value or '').casefold() for value in (label,row['title'],row['file_name'],row['tags'])):
                    items.append({**record, 'path':'', 'name':row['title']})
                if search and folder:
                    root = storage.child(storage.documents_dir(), folder)
                    for entry in entries(root, root, search):
                        items.append({**record, **entry})
        families = family_catalog(conn)
        if search:
            for family in families:
                number = family['number']
                if within and number!=within:
                    continue
                record = {'family':number, 'number':number, 'title':family['name']}
                if any(needle in family[key].casefold() for key in ('number', 'name', 'tags')):
                    items.append({**record, 'path':'', 'name':family['name']})
                root = family_file_root(number, conn)
                for directory in FAMILY_SECTIONS:
                    for entry in entries(root, resolve(root, directory), search):
                        items.append({**record, **entry})
    return {'items':items, 'families':families if not search else []}


def stage_upload(source, size, staged):
    if not 0 <= size <= docs.MAX_PDF_SIZE:
        raise ValueError('单个附件最大 50 MB。')
    remaining = size
    while remaining:
        chunk = source.read(min(remaining, 1024 * 1024))
        if not chunk:
            raise ValueError('上传中断。')
        staged.write(chunk)
        remaining -= len(chunk)
    staged.seek(0)


def add_entry(dest, upload):
    if upload is None:
        dest.mkdir()
        return
    with dest.open('xb') as target:
        try:
            shutil.copyfileobj(upload, target)
        except OSError:
            target.close()
            dest.unlink(missing_ok=True)
            raise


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
            with docs._LOCK:
                if family is not None:
                    with closing(connect()) as conn:
                        if not family_exists(conn, family):
                            raise FileNotFoundError('专利家族不存在。')
                        root = family_file_root(family, conn)
                if catalog_request:
                    response = catalog(query.get('q', '').strip(), query.get('within'))
                elif method == 'GET' and not action:
                    search = query.get('q', '').strip()
                    if family is None:
                        response = listing(record_id, library, relative, search)
                    elif family_home:
                        response = {'items':[{'folder':True, 'path':name, 'name':name, 'standard':True} for name in FAMILY_SECTIONS]}
                    else:
                        response = {'items':entries(root,resolve(root,relative),search)}
                else:
                    if family is None:
                        root, _, record = inspect(record_id, library)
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
                        add_entry(dest, upload)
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
                handler.send_response(200)
                handler.send_header("Content-Type", mime)
                handler.send_header("Content-Disposition", ("inline" if action == 'preview' else "attachment")+"; filename*=UTF-8''"+urllib.parse.quote(path.name))
                handler.send_header("Content-Length", str(os.fstat(download.fileno()).st_size))
                handler.send_header("X-Content-Type-Options", "nosniff")
                handler.end_headers()
                shutil.copyfileobj(download, handler.wfile)
                return True
        handler.json_response(response)
    except (BrokenPipeError, ConnectionResetError):
        return True
    except FileNotFoundError:
        handler.json_response({'error':'文件、目录或专利已不存在。'}, 404)
    except FileExistsError:
        handler.json_response({'error':'名称已存在。'}, 409)
    except (ValueError, TypeError, KeyError, OSError) as exc:
        handler.json_response({'error':str(exc)}, 400)
    return True
