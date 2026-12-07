"""Runtime regressions for Windows EXEs with models but no Tesseract program."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import patent_dashboard.reading.ocr as ocr


class OcrRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.models = self.root / 'models'
        self.models.mkdir()
        (self.models / 'eng.traineddata').touch()
        self.env = patch.dict(os.environ, {'PATENT_TESSERACT_CMD':'', 'PATENT_TESSDATA_DIR':''})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.which = patch.object(ocr.shutil, 'which', return_value=None)
        self.which.start()
        self.addCleanup(self.which.stop)
        self.resources = patch.object(ocr.settings, 'resource_path', return_value=self.models)
        self.resources.start()
        self.addCleanup(self.resources.stop)
        self.appdir = patch.object(ocr.settings, 'app_dir', return_value=self.root)
        self.appdir.start()
        self.addCleanup(self.appdir.stop)

    def test_models_without_engine_do_not_form_a_command(self):
        with patch.object(ocr.sys, 'platform', 'linux'), patch.object(ocr.subprocess, 'run') as run:
            self.assertEqual(ocr.ocr_command(), [])
            run.assert_not_called()

    def test_windows_standard_install_location(self):
        program_files = self.root/'Program Files'
        executable = program_files/'Tesseract-OCR/tesseract.exe'
        executable.parent.mkdir(parents=True)
        executable.touch()
        with patch.object(ocr.sys, 'platform', 'win32'), patch.dict(os.environ, {'ProgramFiles':str(program_files), 'ProgramFiles(x86)':str(self.root/'absent')}):
            command = ocr.ocr_command()
            self.assertEqual(command[0], str(executable))
            self.assertEqual(command[1:], ['--tessdata-dir',str(self.models)])

    def test_windows_per_user_install_location(self):
        local=self.root/'AppData/Local'
        executable=local/'Programs/Tesseract-OCR/tesseract.exe'
        executable.parent.mkdir(parents=True)
        executable.touch()
        with patch.object(ocr.sys,'platform','win32'), patch.dict(os.environ,{'LOCALAPPDATA':str(local)}):
            self.assertEqual(ocr.ocr_command()[0],str(executable))

    def test_windows_portable_runtime_location(self):
        executable = self.root/'ocr/tesseract/tesseract.exe'
        executable.parent.mkdir(parents=True)
        executable.touch()
        with patch.object(ocr.sys, 'platform', 'win32'), patch.object(ocr.shutil, 'which', return_value='C:/old/tesseract.exe'):
            self.assertEqual(ocr.ocr_command()[0], str(executable))

    def test_external_models_are_used_by_a_frozen_portable_app(self):
        models=self.root/'ocr/tessdata'
        models.mkdir(parents=True)
        (models/'eng.traineddata').touch()
        with patch.object(ocr.shutil,'which',return_value='/engine/tesseract'):
            self.assertEqual(ocr.ocr_command()[1:],['--tessdata-dir',str(models)])

    def test_windows_ocr_loads_models_from_unicode_directory(self):
        models = self.root / '中文目录 with spaces' / 'tessdata'
        models.mkdir(parents=True)
        executable = self.root / 'tesseract.exe'
        command = [str(executable), '--tessdata-dir', str(models), '--list-langs']
        with patch.object(ocr.sys, 'platform', 'win32'), patch.object(ocr.subprocess, 'run') as run:
            ocr.run_tesseract(command, capture_output=True)
        run.assert_called_once_with(
            [str(executable.resolve()), '--tessdata-dir', '.', '--list-langs'],
            cwd=models.resolve(),
            capture_output=True,
        )

    def test_invalid_override_does_not_execute_model_flags(self):
        with patch.dict(os.environ, {'PATENT_TESSERACT_CMD':str(self.root/'missing.exe')}):
            self.assertEqual(ocr.ocr_command(), [])

if __name__=='__main__': unittest.main()
