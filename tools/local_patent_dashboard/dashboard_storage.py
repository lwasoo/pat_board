"""Portable patent folder names and containment of local filesystem operations."""
import errno
import re
import time
from pathlib import Path

import dashboard_config as settings


def safe_name(name):
    if (not name or len(name) > 180 or name.startswith('.') or name.endswith((' ', '.'))
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or Path(name).is_reserved()
            or re.fullmatch(r'(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', name, re.I)):
        raise ValueError('名称含有无效字符或 Windows 保留名称。')
    return name


def child(root, name):
    path = root / safe_name(name)
    if path.is_symlink() or path.resolve() != root.resolve() / name or getattr(path, 'is_junction', lambda: False)():
        raise ValueError('不支持链接目录或文件。')
    return path


def documents_dir():
    return child(settings.DATA_DIR.resolve(), 'documents')


def folder_for(conn, record_id, library, hint='', *, active=()):
    table = 'reading_items' if library else 'patents'
    fallback = ('文献-' if library else '台账-') + str(record_id)
    row = conn.execute(f'SELECT * FROM {table} WHERE id=?', (record_id,)).fetchone()
    if not row:
        raise FileNotFoundError('专利已删除。')
    stored = row['folder_name']
    if stored and (stored != fallback or any(child(documents_dir(), stored) in Path(path).parents for path in active)):
        return child(documents_dir(), stored)
    number = row['publication_number'] or hint or ('' if library else row['application_number'])
    key = re.sub(r'[\s,]', '', number.upper()).replace('/', '-')
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9.\-]{1,95}', key) or not re.search(r'\d', key):
        key = fallback
    root = child(documents_dir(), key)
    old = child(documents_dir(), fallback)
    rename = stored == fallback and key != fallback
    if rename:
        docs = 'reading_documents' if library else 'patent_documents'
        prefix = f'documents/{stored}/'
        separate = child(documents_dir(), key + '-' + fallback)
        if old.exists() and root.exists() or not old.exists() and separate.exists():
            # Keep a pending folder's manually added files if another copy exists.
            root = separate
            key = root.name
        conn.execute(f'UPDATE {docs} SET object_path=? || substr(object_path,?) '
                     'WHERE patent_id=? AND substr(object_path,1,?)=?',
                     (f'documents/{key}/', len(prefix)+1, record_id, len(prefix), prefix))
    if stored != key:
        conn.execute(f'UPDATE {table} SET folder_name=? WHERE id=?', (key, record_id))
    if rename and old.exists():
        old.rename(root)
        try:
            conn.commit()
        except Exception:
            root.rename(old)
            raise
    return root


def revision_dir(root):
    parent = child(root, '_原文')
    parent.mkdir(parents=True, exist_ok=True)
    directory = child(parent, str(time.time_ns()))
    directory.mkdir()
    return directory


def prune(path):
    stop = documents_dir()
    while stop in path.parents:
        try:
            path.rmdir()
        except FileNotFoundError:
            pass
        except OSError as exc:
            if exc.errno in (errno.ENOTEMPTY, errno.EEXIST) or getattr(exc, 'winerror', None) == 145:
                return
            raise
        path = path.parent
