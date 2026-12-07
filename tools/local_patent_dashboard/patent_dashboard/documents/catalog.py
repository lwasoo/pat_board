"""Read family directories and manage ordinary attachments."""
import hashlib
import shutil
from contextlib import closing

from patent_dashboard import config as settings
from patent_dashboard.database import connect, family_catalog, family_members
from patent_dashboard.documents import legacy_pdf as docs, storage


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


def listing(record_id, library, relative, search):
    root, title, record = docs.inspect_document(record_id, library)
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
