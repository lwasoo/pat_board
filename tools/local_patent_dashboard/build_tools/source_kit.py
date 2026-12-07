"""Export editable sources with a relocatable Windows build environment."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile

from build_tools.windows import APP_EXE, BUILD_DIR, REPO, ROOT, copy_models, copy_runtime, find_runtime


def keep_python_build_file(relative):
    """Keep the runnable Python/PyInstaller tree and packages used by the board."""
    parts = tuple(part.lower() for part in relative.parts)
    if '__pycache__' in parts or relative.suffix.lower() == '.pyc':
        return False
    if parts[0] in {'doc', 'include', 'libs', 'scripts', 'tcl', 'tools', '.deps-sha256'}:
        return False
    if len(parts) == 1 and parts[0].startswith('python-') and relative.suffix.lower() == '.exe':
        return False
    if parts[:2] == ('lib','tkinter') or parts[:2] == ('lib','idlelib'):
        return False
    if parts[0] == 'dlls' and (relative.name.lower() == '_tkinter.pyd' or relative.name.lower().startswith(('tcl','tk'))):
        return False
    if parts[:2] == ('lib','site-packages') and len(parts) >= 3:
        return parts[2] not in {'pymupdf','fitz'} and not parts[2].startswith(('pymupdf-', 'pymupdf.', 'fitz-'))
    return True


def vendor_dependencies(kit, temporary):
    vendor = REPO / '.offline-build'
    fingerprint = hashlib.sha256()
    build_inputs = (
        ROOT / 'build-requirements.txt',
        ROOT / 'requirements.txt',
        BUILD_DIR / 'setup_ocr.py',
        BUILD_DIR / 'windows.py',
        BUILD_DIR / 'source_kit.py',
    )
    for file in build_inputs:
        fingerprint.update(file.read_bytes())
    requirements_hash = fingerprint.hexdigest()
    manifest_path = vendor / 'manifest.json'
    if manifest_path.is_file() and json.loads(manifest_path.read_text())['requirementsHash'] == requirements_hash:
        return
    archive = temporary / 'dependencies.zip'
    directories = ['.build-python', 'tools/local_patent_dashboard/ocr/tesseract', 'tools/local_patent_dashboard/ocr/tessdata']
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as output:
        for directory in directories:
            for path in sorted((kit / directory).rglob('*')):
                if path.is_file() and '__pycache__' not in path.parts:
                    output.write(path, path.relative_to(kit))
    stage = temporary / 'vendor'
    stage.mkdir()
    parts = []
    digest = hashlib.sha256()
    with archive.open('rb') as source:
        while data := source.read(48 * 1024 * 1024):
            digest.update(data)
            name = f'dependencies.zip.{len(parts) + 1:03d}'
            (stage / name).write_bytes(data)
            parts.append({'name': name, 'sha256': hashlib.sha256(data).hexdigest()})
    (stage / 'manifest.json').write_text(json.dumps({'requirementsHash': requirements_hash, 'sha256': digest.hexdigest(), 'parts': parts}, indent=2) + '\n')
    backup = temporary / 'previous-vendor'
    if vendor.exists():
        vendor.replace(backup)
    try:
        stage.replace(vendor)
    except OSError:
        if backup.exists():
            backup.replace(vendor)
        raise


def build_source_kit(tesseract):
    if sys.platform != 'win32' or struct.calcsize('P') != 8:
        raise ValueError('源码依赖包需要在 Windows x64 上生成。')
    if sys.prefix != sys.base_prefix:
        raise ValueError('请用完整 Python 安装生成依赖包，不能复制虚拟环境。')
    engine = find_runtime(tesseract)
    if not engine:
        raise ValueError('未找到 OCR 引擎。')
    outputs = REPO / 'outputs'
    outputs.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.source-kit-', dir=outputs) as temporary:
        kit = Path(temporary) / '中文离线源码 kit'
        kit.mkdir()
        tracked = subprocess.check_output(['git', 'ls-files', '-z'], cwd=REPO)
        for filename in tracked.decode('utf-8').split('\0'):
            if not filename or filename.startswith('.offline-build/'):
                continue
            source = REPO / filename
            if source.is_symlink():
                raise ValueError(f'源码包不支持符号链接：{filename}')
            destination = kit / filename
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
        # Keep a relocatable installation, including the stdlib, runtime DLLs and build packages.
        base = Path(sys.base_prefix)
        def ignore_unused(directory, names):
            prefix = Path(directory).relative_to(base)
            return [name for name in names if not keep_python_build_file(prefix/name)]
        python_home = kit / '.build-python'
        shutil.copytree(base, python_home, ignore=ignore_unused)
        app = kit / ROOT.relative_to(REPO)
        copy_runtime(engine, app / 'ocr/tesseract')
        copy_models(ROOT / 'ocr/tessdata', app / 'ocr/tessdata')
        (kit / '离线编译说明.txt').write_text(
            '此目录包含完整源码和 Windows x64 编译依赖。\n'
            '修改 tools/local_patent_dashboard 内的 Python、HTML、JS、CSS 后，双击根目录 build.bat。\n'
            '输出程序位于 outputs/单机版专利看板。\n'
            'Python、PyInstaller、PP-OCRv4、Tesseract、DLL 和模型已附带，无需安装。\n'
            '换电脑时复制整个目录，包括 .build-python 和 ocr。\n'
            '已有台账及上传文件请保留在运行程序旁的 data 中。\n', encoding='utf-8-sig')
        env = os.environ.copy()
        env.pop('PYTHONHOME', None)
        env.pop('PYTHONPATH', None)
        env.pop('PATENT_TESSERACT_CMD', None)
        env.pop('PATENT_TESSDATA_DIR', None)
        env['PYTHONNOUSERSITE'] = '1'
        system_root = Path(env.get('SystemRoot', r'C:\Windows'))
        env['PATH'] = str(system_root / 'System32')
        # Exercise the source package with downloads disabled and with only
        # Windows system directories in PATH, using the bundled Python.
        for proxy in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY'):
            env[proxy] = 'http://127.0.0.1:9'
        env['PIP_NO_INDEX'] = '1'
        python = python_home / 'python.exe'
        subprocess.run([str(python), '-c',
                        'import sys, pathlib, PyInstaller, rapidocr_onnxruntime; '
                        'assert pathlib.Path(sys.prefix).resolve() == pathlib.Path(sys.executable).resolve().parent'],
                       cwd=kit, env=env, check=True)
        powershell = system_root / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        subprocess.run([str(powershell), '-NoProfile', '-ExecutionPolicy', 'Bypass',
                        '-File', str(kit / 'build.ps1'), '-NoPause'],
                       cwd=kit, env=env, check=True)
        vendor_dependencies(kit, Path(temporary))
        # Verify restoring the Git-tracked dependency parts through build.bat's
        # normal entry point, with the previously unpacked runtime removed.
        shutil.copytree(REPO / '.offline-build', kit / '.offline-build')
        for directory in (python_home, app / 'ocr/tesseract', app / 'ocr/tessdata'):
            shutil.rmtree(directory)
        subprocess.run([str(powershell), '-NoProfile', '-ExecutionPolicy', 'Bypass',
                        '-File', str(kit / 'build.ps1'), '-NoPause'],
                       cwd=kit, env=env, check=True)
        subprocess.run([str(kit / 'outputs' / '单机版专利看板' / APP_EXE), '--check-drawing-model'],
                       cwd=kit, env=env, check=True, timeout=120)
        shutil.rmtree(kit / '.offline-build')
        # The artifact delivers source + dependencies. Compilation above only
        # verifies that a recipient can build it on a clean computer.
        shutil.rmtree(kit / 'outputs')
        archive = outputs / 'patent-dashboard-source-offline-windows-x64.zip'
        temporary_zip = Path(temporary) / archive.name
        with zipfile.ZipFile(temporary_zip, 'w', zipfile.ZIP_DEFLATED) as output:
            for path in sorted(kit.rglob('*')):
                if path.is_file() and '__pycache__' not in path.parts:
                    output.write(path, Path('patent-dashboard-source') / path.relative_to(kit))
        with zipfile.ZipFile(temporary_zip) as output:
            if output.testzip():
                raise ValueError('源码依赖包 ZIP 校验失败。')
        temporary_zip.replace(archive)
        print(f'源码及离线编译依赖：{archive}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tesseract', required=True)
    args = parser.parse_args()
    try:
        build_source_kit(args.tesseract)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f'源码依赖包生成失败：{exc}', file=sys.stderr)
        raise SystemExit(1)
