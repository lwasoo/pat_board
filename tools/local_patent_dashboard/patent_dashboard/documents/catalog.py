"""Read family directories and manage ordinary attachments."""
import hashlib
import shutil
import stat
from collections import Counter
from contextlib import closing

from patent_dashboard import config as settings
from patent_dashboard.validation import number_key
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
    pending = [directory]
    needle = search.casefold()
    while pending:
        try:
            children = list(pending.pop().iterdir())
        except FileNotFoundError:
            continue
        for path in children:
            if path.name.startswith('.') or path.name == '_原文':
                continue
            try:
                storage.child(path.parent, path.name)
                metadata = path.stat()
            except (ValueError, FileNotFoundError):
                continue
            folder = stat.S_ISDIR(metadata.st_mode)
            if folder and (search or recursive):
                pending.append(path)
            if needle in path.name.casefold():
                result.append({'name':path.name, 'path':path.relative_to(root).as_posix(),
                               'folder':folder, 'size':0 if folder else metadata.st_size})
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
    table = 'reading_items' if library else 'patents'
    with closing(connect()) as conn:
        legacy = conn.execute(f'SELECT legacy_folder FROM {table} WHERE id=?', (record_id,)).fetchone()
    return {'folder':root.name, 'title':title, 'items':items, 'legacyFolder':legacy[0] if legacy else ''}


def catalog(search, within=None):
    """Search both family and member folders, including files added outside the app."""
    items = []
    needle = search.casefold()
    compact = number_key(search)
    with closing(connect()) as conn:
        membership = {(m['scope'],m['id']) for m in family_members(conn, within)} if within else None
        with storage.FILE_LOCK:
            rows = list(conn.execute("""SELECT 'library' scope,r.id,r.title,r.publication_number,'' application_number,
                       r.folder_name,r.tags,d.file_name FROM reading_items r
                       LEFT JOIN reading_documents d ON r.id=d.patent_id
                UNION ALL SELECT 'ledger',p.id,p.title,p.publication_number,p.application_number,p.folder_name,
                       p.tags,d.file_name FROM patents p LEFT JOIN patent_documents d ON p.id=d.patent_id
                ORDER BY id DESC"""))
        folder_counts = Counter(row['folder_name'].casefold() for row in rows if row['folder_name'])
        for row in rows:
            scope = row['scope']
            if membership is not None and (scope,row['id']) not in membership:
                continue
            folder = row['folder_name']
            label = folder or row['publication_number'] or row['application_number'] or row['title']
            record = {'id':row['id'], 'scope':scope, 'title':row['title'], 'number':label}
            fields = (label, row['application_number'], row['publication_number'], row['title'], row['file_name'], row['tags'])
            if (not search or any(needle in (value or '').casefold() for value in fields)
                    or any(compact in number_key(value) for value in fields[:3])):
                items.append({**record, 'path':'', 'name':row['title']})
            if search and folder and folder_counts[folder.casefold()] == 1:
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
