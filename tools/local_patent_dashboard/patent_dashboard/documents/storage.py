"""Portable patent folder names and containment of local filesystem operations."""
import errno
import re
from threading import RLock
import time
from pathlib import Path

import patent_dashboard.config as settings
from patent_dashboard.validation import number_key


FILE_LOCK = RLock()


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


def folder_owners(conn, name):
    return [(table, row[0]) for table in ('patents', 'reading_items')
            for row in conn.execute(f'SELECT id FROM {table} WHERE folder_name=? COLLATE NOCASE', (name,))]


def unique_folder(conn, preferred, fallback):
    names = (preferred, f'{preferred}-{fallback}') if preferred != fallback else (fallback,)
    for name in names:
        root = child(documents_dir(), name)
        if not root.exists() and not folder_owners(conn, name):
            return root
    suffix = 2
    while True:
        name = f'{names[-1]}-{suffix}'
        root = child(documents_dir(), name)
        if not root.exists() and not folder_owners(conn, name):
            return root
        suffix += 1


def folder_for(conn, record_id, library, hint=''):
    table = 'reading_items' if library else 'patents'
    fallback = ('文献-' if library else '台账-') + str(record_id)
    row = conn.execute(f'SELECT * FROM {table} WHERE id=?', (record_id,)).fetchone()
    if not row:
        raise FileNotFoundError('专利已删除。')
    stored = row['folder_name']
    number = row['publication_number'] or hint or ('' if library else row['application_number'])
    preferred = number_key(number).replace(',', '').replace('/', '-')
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9.\-]{1,95}', preferred) or not re.search(r'\d', preferred):
        preferred = fallback

    if stored:
        owners = folder_owners(conn, stored)
        if len(owners) > 1:
            # The record references still identify individual PDFs. The ordinary
            # files in the shared folder have no reliable member attribution.
            for owner_table, owner_id in owners:
                owner_fallback = ('文献-' if owner_table == 'reading_items' else '台账-') + str(owner_id)
                dest = unique_folder(conn, stored, owner_fallback)
                conn.execute(f'UPDATE {owner_table} SET folder_name=?,legacy_folder=folder_name WHERE id=?',
                             (dest.name, owner_id))
            name = conn.execute(f'SELECT folder_name FROM {table} WHERE id=?', (record_id,)).fetchone()[0]
            return child(documents_dir(), name)
        if stored != fallback or preferred == fallback:
            return child(documents_dir(), stored)

    root = unique_folder(conn, preferred, fallback)
    previous = child(documents_dir(), fallback)
    unassigned = child(documents_dir(), preferred)
    legacy_folder = row['legacy_folder']
    if not stored and root != unassigned and unassigned.is_dir() and not folder_owners(conn, preferred):
        legacy_folder = preferred
    conn.execute(f'UPDATE {table} SET folder_name=?,legacy_folder=? WHERE id=?',
                 (root.name, legacy_folder, record_id))
    if stored and previous.exists():
        docs = 'reading_documents' if library else 'patent_documents'
        prefix = f'documents/{stored}/'
        conn.execute(f'UPDATE {docs} SET object_path=? || substr(object_path,?) '
                     'WHERE patent_id=? AND substr(object_path,1,?)=?',
                     (f'documents/{root.name}/', len(prefix)+1, record_id, len(prefix), prefix))
        previous.rename(root)
        try:
            conn.commit()
        except Exception:
            root.rename(previous)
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
