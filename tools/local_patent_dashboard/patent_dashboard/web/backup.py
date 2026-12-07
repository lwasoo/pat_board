"""Local archive download and the preview/confirm restore endpoints."""
import sqlite3
import threading
import time
import urllib.parse
import uuid
import zipfile
from contextlib import contextmanager
from datetime import datetime
from functools import wraps
from pathlib import Path

from patent_dashboard import backup


_idle = threading.Condition()
_active = 0
_maintenance = False
_data_version = uuid.uuid4().hex
DATA_VERSION_HEADER = "X-Patent-Data-Version"


@contextmanager
def maintenance():
    global _maintenance
    with _idle:
        _idle.wait_for(lambda: not _maintenance)
        _maintenance = True
        _idle.wait_for(lambda: not _active)
    try:
        yield
    finally:
        with _idle:
            _maintenance = False
            _idle.notify_all()


def data_version():
    return _data_version


def current_page(handler):
    version = handler.headers.get(DATA_VERSION_HEADER)
    # Command-line API callers can omit the page version. Browser requests,
    # including requests from pages opened before this feature, must send it.
    browser = handler.headers.get('Sec-Fetch-Mode') is not None or handler.headers.get('Origin') is not None
    if version == _data_version or (version is None and not browser):
        return True
    handler.json_response({'error':'档案已恢复或服务已重启，请刷新页面后重试。'}, 409)
    return False


def guard_api(method):
    @wraps(method)
    def request(handler):
        global _active
        path = handler.route().path
        if path == '/api/backup' and method.__name__ in ('do_GET','do_POST'):
            return handle_backup(handler, method.__name__=='do_GET')
        if not path.startswith('/api/'):
            return method(handler)
        with _idle:
            _idle.wait_for(lambda: not _maintenance)
            _active += 1
        try:
            if handler.command == 'GET' or current_page(handler):
                return method(handler)
        finally:
            with _idle:
                _active -= 1
                _idle.notify_all()
    return request


_preview_lock = threading.Lock()
_preview = None


def clear_preview():
    global _preview
    if _preview is not None:
        _preview[2].cleanup()
        _preview = None


def prepare_restore(handler):
    global _preview
    length = int(handler.headers.get('Content-Length','0'))
    if not 0 < length <= backup.MAX_BACKUP_SIZE:
        raise ValueError('请选择 8 GiB 以内的备份 ZIP。')
    with _preview_lock:
        if not current_page(handler):
            return None
        clear_preview()
        temporary = backup.workspace()
        try:
            work = Path(temporary.name)
            archive = work/'upload.zip'
            with archive.open('wb') as file:
                remaining = length
                while remaining:
                    data = handler.rfile.read(min(remaining, 1024*1024))
                    if not data:
                        raise ValueError('上传中断，请重新选择备份。')
                    file.write(data)
                    remaining -= len(data)
            staged = work/'restore'
            summary = backup.unpack_backup(archive, staged)
            archive.unlink()
            token = uuid.uuid4().hex
            _preview = token, time.monotonic(), temporary, staged
            return dict(summary, token=token)
        except BaseException:
            temporary.cleanup()
            raise


def handle_backup(handler, download):
    global _data_version
    try:
        if download:
            with backup.workspace() as directory:
                with maintenance():
                    archive = backup.write_backup(Path(directory))
                name = '专利档案备份-'+datetime.now().strftime('%Y%m%d-%H%M%S')+'.zip'
                with archive.open('rb') as stream:
                    handler.file_response(stream,'application/zip',name)
            return
        origin = handler.headers.get('Origin')
        if origin and urllib.parse.urlsplit(origin).netloc != handler.headers.get('Host'):
            raise ValueError('请在看板内恢复备份。')
        action = urllib.parse.parse_qs(handler.route().query).get('action',[''])[0]
        if action=='preview':
            preview = prepare_restore(handler)
            if preview is not None:
                return handler.json_response(preview)
            return
        if action not in ('restore','cancel'):
            raise ValueError('请选择备份操作。')
        token = handler.read_json().get('token')
        with _preview_lock:
            if not current_page(handler):
                return
            if _preview is None or _preview[0]!=token:
                raise ValueError('恢复预览已失效，请重新选择备份。')
            if action=='cancel':
                clear_preview()
                return handler.json_response({'cancelled':True})
            if time.monotonic()-_preview[1]>3600:
                clear_preview()
                raise ValueError('恢复预览已过期，请重新选择备份。')
            with maintenance():
                previous = backup.restore_backup(_preview[3])
                _data_version = version = uuid.uuid4().hex
            clear_preview()
        handler.json_response({'previous':previous.name,'dataVersion':version})
    except (BrokenPipeError, ConnectionResetError):
        return
    except (ValueError, OSError, sqlite3.Error, zipfile.BadZipFile, RuntimeError, NotImplementedError) as error:
        handler.json_response({'error':str(error)},400)
