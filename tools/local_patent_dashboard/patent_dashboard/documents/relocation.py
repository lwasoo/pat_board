"""Move archived files and keep manuscript selections and label boxes attached."""
import json
import tempfile
from contextlib import closing
from pathlib import Path, PurePosixPath

from patent_dashboard.database import connect, family_exists
from patent_dashboard.documents.catalog import FAMILY_SECTIONS, SECTIONS, family_file_root, resolve
from patent_dashboard.documents.legacy_pdf import inspect_document
from patent_dashboard.documents.storage import FILE_LOCK, safe_name
from patent_dashboard.families import preserve_family_archive


MEMBER_TABLES = {'ledger':'patents', 'library':'reading_items'}
WORD_FOLDERS = {'前案', '一年期定稿'}
WORD_EXTENSIONS = {'.doc', '.docx'}


def owner_root(conn, owner):
    scope, identifier = owner
    if scope == 'family':
        if not family_exists(conn, identifier):
            raise FileNotFoundError('专利家族不存在。')
        return family_file_root(identifier, conn)
    return inspect_document(identifier, scope=='library')[0]


def parse_owner(owner):
    if not isinstance(owner, dict):
        raise ValueError('请选择目标目录。')
    scope, identifier = owner.get('scope'), owner.get('id')
    if scope == 'family' and isinstance(identifier, str) and identifier:
        return scope, identifier
    if scope in MEMBER_TABLES and type(identifier) is int and 0 < identifier < 10**18:
        return scope, identifier
    raise ValueError('请选择有效的目标目录。')


def owner_family(conn, owner):
    scope, identifier = owner
    if scope == 'family':
        return identifier if family_exists(conn, identifier) else None
    table = MEMBER_TABLES[scope]
    fallback = 'application_number' if scope == 'ledger' else "'未归档文献'"
    row = conn.execute(f"SELECT coalesce(nullif(family_number,''),{fallback}) FROM {table} WHERE id=?",
                       (identifier,)).fetchone()
    return row[0] if row else None


def draft_path(path):
    return path.partition('/')[0] in WORD_FOLDERS and PurePosixPath(path).suffix.lower() in WORD_EXTENSIONS


def moved_path(path, source, destination):
    if path == source:
        return destination
    if path.startswith(source+'/'):
        return destination+path[len(source):]
    return None


def move_references(conn, owner, source, target, destination):
    scope, identifier = owner
    if scope == 'family':
        return
    table = MEMBER_TABLES[scope]
    main = conn.execute(f'SELECT main_draft FROM {table} WHERE id=?', (identifier,)).fetchone()[0]
    new_main = moved_path(main, source, destination)
    if new_main:
        if owner != target or not new_main.startswith('一年期定稿/') or not draft_path(new_main):
            raise ValueError('此文件是已选主稿。请将它保留在该专利的一年期定稿目录，或先重新选择主稿。')
        conn.execute(f'UPDATE {table} SET main_draft=? WHERE id=?', (new_main, identifier))

    for member_table in MEMBER_TABLES.values():
        rows = conn.execute(f"SELECT id,prior_draft FROM {member_table} WHERE prior_draft NOT IN ('','null')").fetchall()
        for member_id, selection in rows:
            prior = json.loads(selection)
            if not isinstance(prior,list) or len(prior)!=3 or tuple(prior[:2])!=owner or not isinstance(prior[2],str):
                continue
            new_prior = moved_path(prior[2], source, destination)
            if new_prior:
                if target[0]=='family' or not draft_path(new_prior):
                    raise ValueError('此文件用于前案比对。请先更改比对选择，或将它移入专利的稿件目录。')
                value = json.dumps([*target,new_prior])
                conn.execute(f'UPDATE {member_table} SET prior_draft=? WHERE id=?', (value,member_id))

    prefix = source+'/'
    boxes = conn.execute("""SELECT path,image_version,key,x,y,w,h FROM word_label_boxes WHERE scope=? AND record_id=?
        AND (path=? OR substr(path,1,?)=?)""", (*owner,source,len(prefix),prefix)).fetchall()
    if not boxes:
        return
    if target[0]=='family':
        raise ValueError('此稿件含手工标号框，请将它移到本家族的成员专利目录。')
    conn.execute("""DELETE FROM word_label_boxes WHERE scope=? AND record_id=?
        AND (path=? OR substr(path,1,?)=?)""", (*owner,source,len(prefix),prefix))
    conn.executemany("""INSERT INTO word_label_boxes(scope,record_id,path,image_version,key,x,y,w,h)
        VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(scope,record_id,path,image_version,key)
        DO UPDATE SET x=excluded.x,y=excluded.y,w=excluded.w,h=excluded.h""",
        [(*target,moved_path(path,source,destination),*fields) for path,*fields in boxes])


def validate_destination(entry, name, section):
    extensions = WORD_EXTENSIONS if section in WORD_FOLDERS else {'.pdf'} if section in ('公开版','授权版') else None
    if extensions is None:
        return
    files = [path.name for path in entry.rglob('*') if path.is_file()] if entry.is_dir() else [name]
    if any(PurePosixPath(file).suffix.lower() not in extensions for file in files):
        raise ValueError('稿件目录限 Word 文档。公开版和授权版目录限 PDF。')


def rename_entry(source, destination):
    if source != destination:
        source.rename(destination)
        return
    # A temporary sibling gives Windows a distinct name for case-only renames.
    with tempfile.TemporaryDirectory(prefix='.relocate-', dir=source.parent) as directory:
        staged = Path(directory)/source.name
        source.rename(staged)
        try:
            staged.rename(destination)
        except BaseException:
            staged.rename(source)
            raise


def relocate(owner, relative, body):
    if not relative or relative in SECTIONS:
        raise ValueError('请选择文件或自建文件夹。')
    target = parse_owner(body.get('owner'))
    directory = body['directory']
    name = safe_name(body['name'])
    if not isinstance(directory,str) or (target[0]=='family' and directory.partition('/')[0] not in FAMILY_SECTIONS):
        raise ValueError('请选择有效的目标资料目录。')
    with FILE_LOCK, closing(connect()) as conn:
        root = owner_root(conn, owner)
        target_root = root if target==owner else owner_root(conn, target)
        entry = resolve(root,relative)
        if not entry.exists():
            raise FileNotFoundError('文件已移动或删除。')
        source = entry.resolve().relative_to(root.resolve()).as_posix()
        if source in SECTIONS:
            raise ValueError('默认资料目录固定，可移动目录内的文件。')
        parent = resolve(target_root,directory)
        if directory and parent.is_dir():
            directory = parent.resolve().relative_to(target_root.resolve()).as_posix()
        destination = '/'.join(filter(None,(directory,name)))
        if destination in SECTIONS:
            raise ValueError('该名称已用于默认资料目录。')
        dest = resolve(target_root,destination)
        if owner==target and source==destination:
            return {'path':destination}
        same_case_path = entry.resolve() == dest
        if dest.exists() and not same_case_path:
            raise FileExistsError('名称已存在。')
        if entry.resolve() in dest.parents:
            raise ValueError('请选择此文件夹之外的目标目录。')
        virtual_parent = directory in SECTIONS or (not directory and target[0]!='family')
        if not parent.is_dir() and not virtual_parent:
            raise FileNotFoundError('目标目录不存在。')
        validate_destination(entry,name,destination.partition('/')[0])

        with conn:
            conn.execute('BEGIN IMMEDIATE')
            current_family = owner_family(conn, owner)
            if current_family is None or current_family!=owner_family(conn,target):
                raise ValueError('请选择同一家族内的目标目录。')
            move_references(conn,owner,source,target,destination)
            if target[0]=='family':
                preserve_family_archive(conn,target[1],writing=True)
            parent.mkdir(parents=True,exist_ok=True)
            # Use the canonical spelling as the rollback path on case-insensitive filesystems.
            original = entry.resolve()
            rename_entry(original,dest)
            try:
                conn.commit()
            except BaseException:
                rename_entry(dest,original)
                raise
    return {'path':destination}
