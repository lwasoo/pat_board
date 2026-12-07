"""Locate and run the local OCR fallback used for Word drawing labels."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import patent_dashboard.config as settings


def ocr_command():
    configured = os.environ.get("PATENT_TESSERACT_CMD", "").strip().strip('"')
    portable = settings.app_dir() / "ocr/tesseract/tesseract.exe"
    executable = str(portable) if not configured and sys.platform == "win32" and portable.is_file() else shutil.which(configured or "tesseract")
    if configured and not executable and Path(configured).is_file():
        executable = configured
    if not configured and not executable and sys.platform == "win32":
        # A portable distribution must include the complete runtime (DLLs too).
        candidates = [settings.app_dir() / "ocr/tesseract/tesseract.exe"]
        for variable, default in [("ProgramFiles", "C:/Program Files"), ("ProgramFiles(x86)", "C:/Program Files (x86)")]:
            candidates.append(Path(os.environ.get(variable, default)) / "Tesseract-OCR/tesseract.exe")
        local = os.environ.get("LOCALAPPDATA")
        if local:
            candidates.extend([Path(local)/"Programs/Tesseract-OCR/tesseract.exe", Path(local)/"Tesseract-OCR/tesseract.exe"])
        executable = next((str(path) for path in candidates if path.is_file()), None)
    if not executable:
        # Models are data, not a runnable OCR engine. Never start '--tessdata-dir'.
        return []
    model_dir = os.environ.get("PATENT_TESSDATA_DIR")
    if not model_dir:
        for directory in (settings.app_dir() / "ocr/tessdata", settings.resource_path("ocr/tessdata")):
            if (directory / 'eng.traineddata').is_file():
                model_dir = str(directory)
                break
    command = [executable]
    if model_dir:
        command += ["--tessdata-dir", model_dir]
    return command


def run_tesseract(command, **options):
    if sys.platform == "win32" and "--tessdata-dir" in command:
        # Windows can set a Unicode working directory even when the engine
        # reads its command-line arguments through the ANSI code page.
        command = list(command)
        model_arg = command.index("--tessdata-dir") + 1
        options["cwd"] = Path(command[model_arg]).resolve()
        command[model_arg] = "."
        command[0] = str(Path(command[0]).resolve())
    return subprocess.run(command, **options)
