"""Create and verify full offline archive snapshots."""
import json
import shutil
import sqlite3
import tempfile
import uuid
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import PurePosixPath

from patent_dashboard import config
from patent_dashboard.database import connect, family_catalog, initialize_database
from patent_dashboard.documents.storage import child, safe_name


MAX_BACKUP_SIZE = 8 * 1024 ** 3
MAX_EXPANDED_SIZE = 16 * 1024 ** 3
FORMAT = {"format":"patent-board-backup", "version":1}
DATABASE = "patents.db"


def workspace():
    return tempfile.TemporaryDirectory(prefix='.patent-board-backup-', dir=config.DATA_DIR.resolve().parent)


def write_backup(directory):
    data = config.DATA_DIR.resolve()
    snapshot = directory / DATABASE
    with closing(connect()) as live, closing(sqlite3.connect(snapshot)) as copy:
        live.backup(copy)
        copy.execute("PRAGMA journal_mode=DELETE")
    archive = directory / 'backup.zip'
    total = snapshot.stat().st_size
    excluded = {config.DB_PATH.name.casefold() + suffix for suffix in ('', '-wal', '-shm', '-journal')}
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as output:
        output.writestr('manifest.json', json.dumps(FORMAT))
        output.write(snapshot, 'data/'+DATABASE)
        pending = [data]
        count = 2
        while pending:
            for path in pending.pop().iterdir():
                if path.parent == data and path.name.casefold() in excluded:
                    continue
                checked_path(path.parent, path.name)
                if path.is_dir():
                    pending.append(path)
                elif path.is_file():
                    total += path.stat().st_size
                else:
                    continue
                count += 1
                if total > MAX_EXPANDED_SIZE or count > 100000:
                    raise ValueError('档案过大，请退出看板后备份整个 data 目录。')
                output.write(path, 'data/'+path.relative_to(data).as_posix())
    if archive.stat().st_size > MAX_BACKUP_SIZE:
        raise ValueError('备份超过 8 GiB，请退出看板后备份整个 data 目录。')
    return archive


def checked_path(parent, name):
    if name.startswith('.') and name not in ('.', '..'):
        safe_name('x'+name)
        path = parent/name
        if path.resolve() != parent.resolve()/name or path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
            raise ValueError('备份包含链接路径。')
        return path
    return child(parent, name)


def unpack_backup(archive, target):
    target.mkdir()
    seen = set()
    data = target.resolve()
    attachments = 0
    with zipfile.ZipFile(archive) as source:
        infos = source.infolist()
        if len(infos)>100000 or sum(info.file_size for info in infos)>MAX_EXPANDED_SIZE:
            raise ValueError('备份解压后的大小或文件数超出限制。')
        manifests = [info for info in infos if info.filename=='manifest.json']
        if (len(manifests)!=1 or manifests[0].file_size>2048
                or json.loads(source.read(manifests[0]))!=FORMAT):
            raise ValueError('请选择本看板生成的备份 ZIP。')
        for info in infos:
            name = info.filename
            if name=='manifest.json':
                continue
            folder = info.is_dir()
            relative = PurePosixPath(name[:-1] if folder else name)
            if (name != relative.as_posix()+('/' if folder else '') or relative.parts[:1] != ('data',)
                    or len(relative.parts)<2 or info.flag_bits & 1
                    or (info.external_attr >> 16) & 0o170000 == 0o120000):
                raise ValueError('备份内含无效文件路径。')
            parts = relative.parts[1:]
            key = '/'.join(parts).casefold()
            if key in seen or (len(parts)==1 and key in {DATABASE+s for s in ('-wal','-shm','-journal')}):
                raise ValueError('备份含重复文件或 SQLite 临时文件。')
            seen.add(key)
            path = data
            for part in parts[:-1]:
                path = checked_path(path, part)
                path.mkdir(exist_ok=True)
            base_name = config.DB_PATH.name if len(parts)==1 and parts[0]==DATABASE else parts[-1]
            destination = checked_path(path, base_name)
            if folder:
                destination.mkdir(exist_ok=True)
                continue
            with source.open(info) as content, destination.open('xb') as output:
                shutil.copyfileobj(content, output, length=1024*1024)
            if len(parts)>1 and parts[0] in ('documents','families'):
                attachments += 1
    db = data/config.DB_PATH.name
    if not db.is_file():
        raise ValueError('备份中缺少数据库。')
    with closing(sqlite3.connect(db.as_uri()+'?mode=ro&immutable=1',uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA trusted_schema=OFF')
        required = {'patents','reading_items','patent_documents','reading_documents','fees',
                    'family_profiles','family_file_keys','word_label_boxes'}
        given = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if (not required.issubset(given) or conn.execute('PRAGMA integrity_check').fetchone()[0]!='ok'
                or conn.execute('PRAGMA foreign_key_check').fetchone()):
            raise ValueError('备份数据库未通过完整性检查。')
        return dict(families=len(family_catalog(conn)), patents=conn.execute('SELECT count(*) FROM patents').fetchone()[0],
                    readingItems=conn.execute('SELECT count(*) FROM reading_items').fetchone()[0],
                    fees=conn.execute('SELECT count(*) FROM fees').fetchone()[0], attachments=attachments)


def previous_path():
    data = config.DATA_DIR.resolve()
    return data.with_name('.'+data.name+'-restore-previous')


def archive_previous(old):
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    saved = old.with_name(f'{config.DATA_DIR.name}-恢复前-{stamp}-{uuid.uuid4().hex[:6]}')
    old.rename(saved)
    return saved


def recover_interrupted_restore():
    old = previous_path()
    if old.exists():
        if config.DATA_DIR.exists():
            archive_previous(old)
        else:
            old.rename(config.DATA_DIR)


def restore_backup(staged):
    recover_interrupted_restore()
    data = config.DATA_DIR.resolve()
    old = previous_path()
    data.rename(old)
    try:
        staged.rename(data)
        initialize_database()
    except BaseException:
        if data.exists():
            data.rename(staged)
        old.rename(data)
        raise
    try:
        return archive_previous(old)
    except OSError:
        return old
