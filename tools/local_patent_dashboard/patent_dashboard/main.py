"""Start the dashboard or run the checks used by the offline Windows bundle."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
import zipfile
from http.server import ThreadingHTTPServer

from patent_dashboard import config as settings
from patent_dashboard.config import APP_NAME, load_config
from patent_dashboard.database import initialize_database
from patent_dashboard.web.server import PatentHandler


def server_url(config: dict) -> str:
    return f"http://127.0.0.1:{config['port']}"


def existing_server(url: str) -> bool:
    try:
        with urllib.request.urlopen(url + "/health", timeout=1.5) as response:
            return json.load(response).get("mode") == "local"
    except Exception:
        return False


def check_drawing_model() -> bool:
    from io import BytesIO

    from PIL import Image, ImageDraw, ImageFont

    from patent_dashboard.reading.manuscript import word_model_labels

    sample = Image.new("RGB", (320, 160), "white")
    ImageDraw.Draw(sample).text((112, 56), "116B", font=ImageFont.load_default(size=36), fill="black")
    png = BytesIO()
    sample.save(png, format="PNG")
    return any(label["key"] == "116B" and label["w"] > 0 for label in word_model_labels(png.getvalue()))


def check_runtime() -> bool:
    from patent_dashboard.reading.manuscript import word_reader

    with tempfile.TemporaryDirectory() as directory:
        sample = Path(directory) / "校验.docx"
        with zipfile.ZipFile(sample, "w") as archive:
            archive.writestr(
                "word/document.xml",
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body><w:p><w:r><w:t>稿件</w:t></w:r></w:p></w:body></w:document>',
            )
        document, _ = word_reader(sample)

    assets = ("shared/dossier.js", "reader/manuscript.js")
    return document["description"][0]["segments"] == [["稿件"]] and all(
        (settings.STATIC_DIR / name).is_file() for name in assets
    )


def main() -> None:
    if "--check-drawing-model" in sys.argv:
        raise SystemExit(0 if check_drawing_model() else 1)
    if "--check-runtime" in sys.argv:
        raise SystemExit(0 if check_runtime() else 1)
    if "--check-reminders" in sys.argv:
        return
    config = load_config()
    url = server_url(config)
    if existing_server(url):
        webbrowser.open(url)
        return
    initialize_database()
    try:
        server = ThreadingHTTPServer((config["host"], config["port"]), PatentHandler)
    except OSError as exc:
        message = f"启动失败：无法监听端口 {config['port']}。\n{exc}"
        if sys.platform == 'win32':
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message, APP_NAME, 0x10)
        else:
            print(message, file=sys.stderr)
        return
    if config["open_browser"]:
        threading.Thread(target=lambda: (time.sleep(0.7), webbrowser.open(url)), daemon=True).start()
    server.serve_forever(poll_interval=0.3)
    server.server_close()
