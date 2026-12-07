"""Portable bundle filesystem/validation regressions; native Windows is not emulated."""
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import build_tools.windows as bundle
from build_tools.source_kit import keep_python_build_file
from patent_dashboard import main as app


class WindowsBundleTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root=Path(self.temporary.name)

    def fixture_bundle(self, name='bundle'):
        root=self.root/name
        root.mkdir()
        for filename in bundle.MANAGED:
            if filename=='ocr':continue
            (root/filename).write_text('new '+filename,encoding='utf-8')
        (root/'ocr/tesseract').mkdir(parents=True)
        (root/'ocr/tesseract/tesseract.exe').write_bytes(b'engine')
        (root/'ocr/tesseract/lept.dll').write_bytes(b'dll')
        (root/'ocr/tessdata').mkdir()
        (root/'ocr/tessdata/eng.traineddata').write_bytes(b'model')
        return root

    def test_copy_engine_dlls_and_licenses_without_private_files(self):
        source=self.root/'installed';source.mkdir()
        for name in ['tesseract.exe','lept.dll','LICENSE.txt','uninstall.exe','personal.db','private-notes.txt']:
            (source/name).write_bytes(name.encode())
        (source/'plugins').mkdir();(source/'plugins/codec.dll').write_bytes(b'codec')
        (source/'tessdata').mkdir();(source/'tessdata/unneeded.traineddata').write_bytes(b'old model')
        target=self.root/'portable'
        bundle.copy_runtime(source/'tesseract.exe',target)
        self.assertEqual((target/'plugins/codec.dll').read_bytes(),b'codec')
        self.assertTrue((target/'LICENSE.txt').is_file())
        self.assertFalse((target/'uninstall.exe').exists())
        self.assertFalse((target/'personal.db').exists())
        self.assertFalse((target/'private-notes.txt').exists())
        self.assertFalse((target/'tessdata').exists())

    def test_missing_model_is_rejected(self):
        source=self.root/'models';source.mkdir()
        with self.assertRaisesRegex(ValueError,'eng.traineddata'):
            bundle.copy_models(source,self.root/'target')
        (source/'eng.traineddata').write_bytes(b'label model')
        (source/'chi_sim.traineddata').write_bytes(b'old PDF model')
        bundle.copy_models(source,self.root/'target')
        self.assertEqual([p.name for p in (self.root/'target').iterdir()], ['eng.traineddata'])

    def test_offline_source_kit_keeps_build_and_drawing_runtime(self):
        kept = ('python.exe', 'python311.dll', 'DLLs/_sqlite3.pyd', 'Lib/zipfile.py',
                'Lib/site-packages/PyInstaller/__init__.py', 'Lib/site-packages/rapidocr_onnxruntime/models/rec.onnx')
        removed = ('python-3.11.9-amd64.exe', 'Doc/python.chm', 'tcl/tcl8.6', 'DLLs/_tkinter.pyd',
                   'Lib/site-packages/PyMuPDF-1.26.0.dist-info', 'Lib/site-packages/pymupdf', 'Lib/site-packages/fitz')
        for path in kept+removed:
            with self.subTest(path=path):
                self.assertEqual(keep_python_build_file(Path(path)), path in kept)

    def test_zip_whitelist_and_publish_preserve_existing_data(self):
        stage=self.fixture_bundle()
        (stage/'data').mkdir();(stage/'data/patents.db').write_bytes(b'NEVER DISTRIBUTE')
        bundle.write_launcher(stage)
        archive=self.root/'new.zip';bundle.make_archive(stage,archive)
        with zipfile.ZipFile(archive) as z:
            self.assertIsNone(z.testzip())
            names=z.namelist()
            self.assertTrue(any(n.endswith('/start.bat') for n in names))
            self.assertTrue(any(n.endswith('/ocr/tesseract/lept.dll') for n in names))
            self.assertFalse(any('/data/' in n for n in names))
        target=self.root/'output';(target/'data').mkdir(parents=True)
        (target/'data/patents.db').write_bytes(b'USER DATA')
        bundle.publish_bundle(stage,target,archive,self.root/'published.zip')
        self.assertEqual((target/'data/patents.db').read_bytes(),b'USER DATA')
        launcher=(target/'start.bat').read_bytes()
        self.assertIn(b'PATENT_TESSERACT_CMD=%~dp0ocr\\tesseract\\tesseract.exe',launcher)
        self.assertIn(b'PATENT_TESSDATA_DIR=%~dp0ocr\\tessdata',launcher)
        self.assertIn(b'\r\n',launcher)

    def test_locked_ocr_retains_validated_bundle_and_restores_existing_installation(self):
        stage=self.fixture_bundle('待更新-sample portable')
        target=self.fixture_bundle('old')
        for name in bundle.MANAGED:
            if name!='ocr':
                (target/name).write_text('OLD',encoding='utf-8')
        (target/'ocr/tesseract/tesseract.exe').write_bytes(b'old engine')
        (target/'data').mkdir()
        (target/'data/patents.db').write_bytes(b'USER DATA')
        archive=stage/'patent-dashboard-windows-x64.zip'
        bundle.make_archive(stage,archive)
        real_replace=Path.replace

        def replace(path,destination):
            if path==stage/'ocr' or (path.parent.name=='incoming' and destination==target/'ocr'):
                denied=PermissionError('simulated OCR access denied')
                denied.winerror=5
                raise denied
            return real_replace(path,destination)

        with patch.object(Path,'replace',new=replace), patch.object(bundle.time,'sleep') as sleep:
            with self.assertRaisesRegex(ValueError,'已有 data 未修改') as failure:
                bundle.publish_bundle(stage,target,archive,self.root/'published.zip')
        self.assertIn(str(stage),str(failure.exception))
        self.assertEqual(sleep.call_count,4)
        self.assertEqual((target/'data/patents.db').read_bytes(),b'USER DATA')
        for name in bundle.MANAGED:
            if name!='ocr':
                self.assertEqual((target/name).read_text(encoding='utf-8'),'OLD')
        self.assertEqual((target/'ocr/tesseract/tesseract.exe').read_bytes(),b'old engine')
        self.assertEqual((stage/bundle.APP_EXE).read_text(encoding='utf-8'), 'new '+bundle.APP_EXE)
        self.assertEqual((stage/'ocr/tesseract/tesseract.exe').read_bytes(), b'engine')
        self.assertEqual((stage/'ocr/tessdata/eng.traineddata').read_bytes(), b'model')
        with zipfile.ZipFile(archive) as package:
            self.assertIsNone(package.testzip())
        self.assertFalse((stage/'data').exists())
        self.assertFalse(list(self.root.glob('.portable-publish-*')))

    def test_transient_publish_lock_retries_the_replace(self):
        stage=self.fixture_bundle()
        target=self.fixture_bundle('old')
        (target/'ocr/tesseract/tesseract.exe').write_bytes(b'old engine')
        real_replace=Path.replace
        attempts=0

        def replace(path,destination):
            nonlocal attempts
            if path.parent.name=='incoming' and destination==target/'ocr':
                attempts+=1
                if attempts==1:
                    denied=PermissionError('simulated sharing violation')
                    denied.winerror=32
                    raise denied
            return real_replace(path,destination)

        with patch.object(Path,'replace',new=replace), patch.object(bundle.time,'sleep') as sleep:
            bundle.publish_bundle(stage,target)
        sleep.assert_called_once_with(0.2)
        self.assertEqual(attempts,2)
        self.assertEqual((target/'ocr/tesseract/tesseract.exe').read_bytes(),b'engine')

    @unittest.skipUnless(sys.platform=='win32', 'Windows file sharing semantics')
    def test_native_windows_lock_preserves_the_ready_bundle(self):
        import ctypes
        from ctypes import wintypes

        stage=self.fixture_bundle()
        target=self.fixture_bundle('old')
        installed=target/bundle.APP_EXE
        installed.write_bytes(b'old app')
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        create=kernel.CreateFileW
        create.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,wintypes.LPVOID,
                         wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
        create.restype=wintypes.HANDLE
        kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        # Open with read/write sharing but omit FILE_SHARE_DELETE.
        handle=create(str(installed),0x80000000,3,None,3,0x80,None)
        if handle==ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            with patch.object(bundle.time,'sleep'), self.assertRaisesRegex(ValueError,'已验证的新程序保存在'):
                bundle.publish_bundle(stage,target)
            self.assertEqual(installed.read_bytes(),b'old app')
            self.assertTrue((stage/bundle.APP_EXE).is_file())
            self.assertTrue((stage/'ocr/tesseract/tesseract.exe').is_file())
        finally:
            kernel.CloseHandle(handle)

    def test_rollback_continues_if_one_old_file_cannot_be_restored(self):
        stage=self.fixture_bundle()
        target=self.fixture_bundle('old')
        (target/bundle.APP_EXE).write_bytes(b'old app')
        (target/'ocr/tesseract/tesseract.exe').write_bytes(b'old engine')
        real_replace=Path.replace

        def replace(path,destination):
            if destination==target/'ocr':
                raise PermissionError('simulated OCR output lock')
            return real_replace(path,destination)

        with patch.object(Path,'replace',new=replace):
            with self.assertRaisesRegex(ValueError,'旧程序文件暂未恢复') as failure:
                bundle.publish_bundle(stage,target)
        self.assertIn(str(stage),str(failure.exception))
        self.assertEqual((target/bundle.APP_EXE).read_bytes(),b'old app')
        transaction,=self.root.glob('.portable-publish-*')
        self.assertEqual((transaction/'previous/ocr/tesseract/tesseract.exe').read_bytes(),b'old engine')
        self.assertEqual((stage/'ocr/tesseract/tesseract.exe').read_bytes(),b'engine')

    def test_relocated_validation_runs_tesseract_and_packaged_app(self):
        stage=self.fixture_bundle('移动后的 portable bundle')
        calls=[]
        def run(args,**kwargs):
            calls.append((args,kwargs))
            self.assertEqual(kwargs['cwd'],stage)
            if '--check-runtime' not in args and '--check-drawing-model' not in args:
                self.assertIn(str(stage/'ocr/tesseract'),kwargs['env']['PATH'])
            if '--version' in args:return subprocess.CompletedProcess(args,0,b'tesseract v5.5.0\n',b'')
            if '--list-langs' in args:return subprocess.CompletedProcess(args,0,b'List of available languages (1):\neng\n',b'')
            if '--check-runtime' in args or '--check-drawing-model' in args:
                self.assertNotIn('PATENT_TESSERACT_CMD',kwargs['env'])
                self.assertNotIn('PATENT_TESSDATA_DIR',kwargs['env'])
                return subprocess.CompletedProcess(args,0,b'',b'')
            self.assertTrue(kwargs['input'].startswith(b'\x89PNG'))
            return subprocess.CompletedProcess(args,0,b'PORTABLE OCR 12345\n',b'')
        with patch.object(bundle.subprocess,'run',side_effect=run):
            self.assertIn('5.5.0',bundle.validate_runtime(stage))
        self.assertEqual(len(calls),5)
        self.assertEqual({c[0][c[0].index('-l')+1] for c in calls if '-l' in c[0]},{'eng'})

    def test_nonworking_engine_is_not_accepted(self):
        stage=self.fixture_bundle()
        with patch.object(bundle.subprocess,'run',return_value=subprocess.CompletedProcess([],1,b'',b'DLL missing')):
            with self.assertRaisesRegex(ValueError,'完整依赖 DLL'):
                bundle.validate_runtime(stage)

    def test_runtime_probe_does_not_start_service_or_create_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            for name in ('shared/dossier.js', 'reader/manuscript.js'):
                asset = assets / name
                asset.parent.mkdir(exist_ok=True)
                asset.touch()
            for static_dir, code in [(assets,0),(assets/'empty',1)]:
                with (self.subTest(code=code), patch.object(app.sys,'argv',['app','--check-runtime']),
                      patch.object(app.settings,'STATIC_DIR',static_dir),
                      patch.object(app,'initialize_database') as database,
                      patch.object(app,'LocalServer') as http):
                    with self.assertRaises(SystemExit) as result:
                        app.main()
                    self.assertEqual(result.exception.code,code)
                    database.assert_not_called()
                    http.assert_not_called()

    def test_retired_reminder_command_does_not_start_service(self):
        with (patch.object(app.sys, 'argv', ['app', '--check-reminders']),
              patch.object(app.sys, 'stderr'), patch.object(app, 'LocalServer') as server):
            with self.assertRaises(SystemExit) as result:
                app.main()
            self.assertEqual(result.exception.code, 2)
            server.assert_not_called()

    def test_same_port_cannot_open_a_different_dashboard_database(self):
        server = app.LocalServer(('127.0.0.1', 0), app.PatentHandler)
        self.addCleanup(server.server_close)
        with patch.object(app.settings, 'DB_PATH', self.root/'a/patents.db'):
            server.instance_key = app.settings.instance_key()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        config = dict(host='127.0.0.1', port=server.server_port, open_browser=False)
        with (patch.object(app, 'load_config', return_value=config), patch.object(app.webbrowser, 'open') as browser,
              patch.object(app, 'initialize_database') as initialize, patch.object(app.sys, 'argv', ['app']),
              patch.object(app.sys, 'platform', 'test')):
            with patch.object(app.settings, 'DB_PATH', self.root/'a/patents.db'):
                app.main()
                browser.assert_not_called()
                initialize.assert_not_called()
            with patch.object(app.settings, 'DB_PATH', self.root/'b/patents.db'):
                with self.assertRaises(SystemExit) as failure:
                    app.main()
                self.assertEqual(failure.exception.code, 1)
                browser.assert_not_called()
                initialize.assert_not_called()


if __name__=='__main__':unittest.main()
