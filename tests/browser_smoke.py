"""Self-contained browser smoke test; fake inference, real HTTP/CORS/media paths.

Install playwright and its Chromium browser, then run: python tests/browser_smoke.py
Set BROWSER_CHANNEL=chrome to use an installed Chrome instead.
"""
import functools
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["KIKAO_NO_AUTOAPP"] = "1"
os.environ["GENERATE_AI_SLIDES"] = "0"
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server
from app import create_app
import build_frontend
import services

TOKEN = "browser-test-only-" + "x" * 40


class Transcriber:
    name = "fake"
    ready = True
    model = "fake"
    parallel = False

    def transcribe(self, path, language, prompt=None):
        return [services.Segment(0, 1, "Joel will review the maps.")]


class Writer:
    name = "gemini"
    label = "Test provider"
    ready = True
    model = "test-model"

    def write(self, messages, model=None):
        return "# Report\n\n## Decisions\n- Review maps.\n\n<script>window.untrustedReportRan=true</script>", "test-model"


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def main():
    with tempfile.TemporaryDirectory(prefix="meeting-browser-") as tmp:
        tmp = Path(tmp)
        shutil.copytree(ROOT / "templates", tmp / "templates")
        shutil.copytree(ROOT / "static", tmp / "static")
        build_frontend.ROOT = tmp
        os.environ["MEETING_API_BASE"] = "https://build-placeholder.example"
        public = build_frontend.build()
        frontend = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(QuietHandler, directory=str(public)))
        origin = f"http://127.0.0.1:{frontend.server_port}"
        os.environ["ALLOWED_ORIGINS"] = origin
        app = create_app(tmp / "data", Transcriber(), Writer(), access_token=TOKEN)
        backend = make_server("127.0.0.1", 0, app, threaded=True)
        (public / "runtime-config.js").write_text(f"window.MEETING_API_BASE = 'http://127.0.0.1:{backend.server_port}';", encoding="utf-8")
        for server in (backend, frontend):
            threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as playwright:
                launch = {"headless": True}
                if os.environ.get("BROWSER_CHANNEL"):
                    launch["channel"] = os.environ["BROWSER_CHANNEL"]
                browser = playwright.chromium.launch(**launch)
                page = browser.new_page()
                page.route("https://fonts.googleapis.com/**", lambda route: route.abort())
                page.route("https://fonts.gstatic.com/**", lambda route: route.abort())
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(origin)
                # Sign-in is the explicit readiness signal: API initialization awaits it.
                page.locator("#accessDialog[open]").wait_for()
                page.locator("#accessToken").fill("wrong")
                page.locator("#accessForm button").click()
                page.get_by_text("That access token is not valid.").wait_for()
                page.locator("#accessToken").fill(TOKEN)
                page.locator("#accessForm button").click()
                page.wait_for_function("!document.querySelector('#accessDialog').open")
                page.locator("#tabUpload").click()
                payload = {"meeting": {"title": "Historical", "created_at": 946684800},
                           "segments": [{"start": 0, "end": 1, "text": "Review maps."}]}
                page.locator("#fileInput").set_input_files({"name": "meeting.json", "mimeType": "application/json", "buffer": json.dumps(payload).encode()})
                page.locator("#uploadBtn").click()
                page.locator("#report h1").wait_for()
                assert page.evaluate("window.untrustedReportRan") is None
                page.locator("#editReport").click()
                page.locator("#reportEditor").fill("# Edited\n\n| A | B |\n|---|---|\n| X | Y |\n\n<script>alert(1)</script>")
                page.locator("#editReport").click()
                page.get_by_role("heading", name="Edited", exact=True).wait_for()
                page.locator("#downloadToggle").click()
                with page.expect_download() as info:
                    page.locator('[data-dl="report.html"]').click()
                exported = Path(info.value.path()).read_text(encoding="utf-8")
                assert "<script>" not in exported and "<table>" in exported
                # Real media upload/probe and signed cross-origin audio access.
                audio = io.BytesIO()
                with wave.open(audio, "wb") as wav:
                    wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(16000)
                    wav.writeframes(b"\0\0" * 16000)
                page.locator("#fileInput").set_input_files({"name": "sample.wav", "mimeType": "audio/wav", "buffer": audio.getvalue()})
                page.locator("#uploadBtn").click()
                page.wait_for_function("document.querySelector('#player').src.includes('/audio?access=')")
                page.evaluate("document.querySelector('#player').load()")
                page.wait_for_function("document.querySelector('#player').duration > 0")
                assert not errors, errors
                page.locator("#signOut").click()
                page.locator("#accessDialog[open]").wait_for()
                browser.close()
            print("Browser smoke passed: authentication, CORS, transcript import, safe rendering, editing, signed export, audio upload/playback metadata, sign-out.")
        finally:
            backend.shutdown(); frontend.shutdown()
            backend.server_close(); frontend.server_close()


if __name__ == "__main__":
    main()
