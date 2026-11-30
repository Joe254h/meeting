"""ICPAC Minutes: record a Teams / Google Meet meeting in the browser, transcribe it with
Whisper (English or Kiswahili) and turn it into a formatted report via OpenRouter."""

from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

from flask import Flask, Request, Response, jsonify, render_template, request, send_file  # noqa: E402
from werkzeug.exceptions import BadRequest  # noqa: E402
from security import install_security  # noqa: E402

import exports  # noqa: E402
import services  # noqa: E402
from services import LANGUAGES, MAX_MINUTES, REPORT_LANGUAGES, Processor, Store  # noqa: E402

# MAX_MINUTES is re-read from services at request time so tests can change it.

UPLOAD_EXTENSIONS = {".webm", ".ogg", ".wav", ".mp3", ".m4a", ".mp4", ".flac", ".aac"}
CHUNK_LIMIT = 8 * 1024 * 1024


class LimitedRequest(Request):
    @property
    def max_content_length(self):
        if self.path.startswith("/api/sessions/") and self.path.endswith("/chunk"):
            return CHUNK_LIMIT
        if self.is_json:
            return 1024 * 1024
        return super().max_content_length


def create_app(data_dir: Path | None = None, transcriber=None, writer=None, *,
               access_token=None, allow_unauthenticated=False) -> Flask:
    app = Flask(__name__)
    app.request_class = LimitedRequest
    media_token = install_security(app, access_token, allow_unauthenticated)
    # Local updates must refresh cached templates and static URLs after a reload.
    app.config["TEMPLATES_AUTO_RELOAD"] = True

    @app.url_defaults
    def static_version(endpoint, values):
        if endpoint == "static" and "filename" in values:
            asset = Path(app.static_folder) / values["filename"]
            if asset.is_file():
                values.setdefault("v", str(asset.stat().st_mtime_ns))

    @app.after_request
    def refresh_workspace(response):
        if request.endpoint == "index":
            response.headers["Cache-Control"] = "no-cache"
        return response
    # An hour of uncompressed stereo WAV is about 700 MB, so allow up to 1 GB.
    app.config["MAX_CONTENT_LENGTH"] = int(os.environ.get("MAX_UPLOAD_MB", "1024")) * 1024 * 1024

    store = Store(data_dir or Path(os.environ.get("DATA_DIR", BASE_DIR / "data")))
    processor = Processor(store, transcriber, writer)
    processor.recover()
    app.extensions["kikao"] = {"store": store, "processor": processor}

    def public(meta: dict) -> dict:
        sid = meta["id"]
        out = dict(meta)
        out["has_audio"] = store.audio_path(sid).exists()
        out["has_transcript"] = (store.dir(sid) / "transcript.json").exists()
        out["has_report"] = (store.dir(sid) / "report.md").exists()
        out["has_slides"] = (store.dir(sid) / "slides.json").exists()
        out["media_token"] = media_token(sid)
        return out

    def get_or_404(sid: str):
        try:
            return store.load(sid), None
        except KeyError:
            return None, (jsonify({"error": "That meeting no longer exists."}), 404)

    def meeting_fields(body, fallback=None):
        started = body.get("meeting_started_at", fallback)
        zone = body.get("timezone", "UTC")
        try:
            return services.validate_meeting_time(started, zone)
        except ValueError as exc:
            raise BadRequest(str(exc)) from exc

    @app.errorhandler(services.JobBusyError)
    def busy_job(error):
        return jsonify(error=str(error)), 409

    @app.errorhandler(services.QueueLimitError)
    def full_queue(error):
        return jsonify(error=str(error)), 429

    @app.errorhandler(services.StorageLimitError)
    def storage_full(error):
        return jsonify(error=str(error)), 413

    # pages --------------------------------------------------------------------
    @app.get("/")
    def index():
        # APP_NAME in .env renames the app; the first word is shown bold in the top bar.
        name = os.environ.get("APP_NAME", "").strip() or "ICPAC Minutes"
        first, _, rest = name.partition(" ")
        return render_template("index.html", max_minutes=MAX_MINUTES, app_name=name,
                               name_first=first, name_rest=rest,
                               ephemeral=os.environ.get("HOSTED_EPHEMERAL") == "1")

    @app.get("/health")
    def health():
        return jsonify({"ok": True, "ui_version": "forecast-desk-audio-v2",
                        "report_provider": getattr(processor.writer, "name", "configured"),
                        "report_model_ready": processor.writer.ready})

    @app.get("/runtime-config.js")
    def runtime_config():
        return Response("window.MEETING_API_BASE = '';", mimetype="application/javascript")

    # config -------------------------------------------------------------------
    @app.get("/api/config")
    def config():
        t, w = processor.transcriber, processor.writer
        return jsonify({
            "languages": LANGUAGES,
            "report_languages": REPORT_LANGUAGES,
            "max_minutes": MAX_MINUTES,
            "transcriber": {"backend": t.name, "ready": t.ready,
                            "label": getattr(t, "label", t.name), "key_name": getattr(t, "key_name", None),
                            "model": getattr(t, "model", None) or getattr(t, "model_name", None)},
            "writer": {"ready": w.ready, "model": w.model,
                       "backend": getattr(w, "name", "openrouter"),
                       "label": getattr(w, "label", "configured writer")},
        })

    @app.get("/api/template")
    def get_template():
        return jsonify({"template": store.get_template(), "default": services.DEFAULT_TEMPLATE})

    @app.get("/api/gpu-quota")
    def gpu_quota():
        if getattr(processor.transcriber,"name","") != "hf_gpu" and getattr(processor.writer,"name","") != "hf_gpu":
            return jsonify({"enabled": False})
        from quota_guard import require_gpu_quota
        try:
            quota = require_gpu_quota(os.environ.get("HF_TOKEN", ""), 0)
            return jsonify({"enabled":True, **quota})
        except RuntimeError as error:
            return jsonify({"enabled":True,"error":str(error)}), 503

    @app.get("/api/settings")
    def get_settings():
        return jsonify(store.get_settings())

    @app.put("/api/settings")
    def put_settings():
        return jsonify(store.set_settings(request.get_json(silent=True) or {}))

    @app.put("/api/template")
    def put_template():
        text = (request.get_json(silent=True) or {}).get("template", "")
        if len(text) > 20_000:
            return jsonify({"error": "Keep the template under 20,000 characters."}), 400
        return jsonify({"template": store.set_template(text)})

    # sessions -----------------------------------------------------------------
    @app.get("/api/sessions")
    def list_sessions():
        return jsonify({"sessions": [public(m) for m in store.list()]})

    @app.post("/api/sessions")
    def create_session():
        body = request.get_json(silent=True) or {}
        try:
            started, zone = meeting_fields(body, services.time.time())
            meta = store.create(body.get("title", ""), body.get("language", ""),
                                body.get("report_language", "same"), "live", started, zone)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(public(meta)), 201

    @app.post("/api/sessions/upload")
    def upload_session():
        file = request.files.get("audio")
        if not file or not file.filename:
            return jsonify({"error": "Choose an audio file to upload."}), 400
        ext = Path(file.filename).suffix.lower()
        if ext not in UPLOAD_EXTENSIONS:
            return jsonify({"error": "Upload a .webm, .wav, .mp3, .m4a, .mp4, .ogg, .flac or .aac file."}), 400
        file.stream.seek(0, 2)
        size = file.stream.tell()
        file.stream.seek(0)
        if size > int(os.environ.get("MAX_SESSION_MB", "1024")) * 1024 * 1024:
            return jsonify(error="That file exceeds the per-meeting storage limit."), 413
        try:
            started, zone = meeting_fields(request.form)
            meta = store.create(request.form.get("title") or Path(file.filename).stem,
                                request.form.get("language", ""),
                                request.form.get("report_language", "same"), "upload", started, zone)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        meta = store.update(meta["id"], audio_ext=ext)
        path = store.audio_path(meta["id"])
        try:
            reserve = int(os.environ.get("MIN_FREE_DISK_MB", "100")) * 1024 * 1024
            if services.shutil.disk_usage(store.root).free < (request.content_length or 0) + reserve:
                raise services.StorageLimitError("Not enough server storage for this upload.")
            file.save(path)
            duration = services.probe_duration(path)
        except services.StorageLimitError:
            store.delete(meta["id"])
            raise
        except (RuntimeError, OSError):
            store.delete(meta["id"])
            return jsonify({"error": "That file has no audio the app can read. Try MP3, M4A or WAV."}), 400
        if duration > services.MAX_MINUTES * 60 + 30:
            store.delete(meta["id"])
            return jsonify({"error": f"That recording is {round(duration / 60)} minutes long. "
                                     f"Upload one that is {services.MAX_MINUTES} minutes or shorter."}), 400
        store.update(meta["id"], audio_bytes=path.stat().st_size, duration_seconds=round(duration, 1))
        processor.submit(meta["id"], model=request.form.get("model") or None)
        return jsonify(public(store.load(meta["id"]))), 201

    @app.post("/api/sessions/import-transcript")
    def import_transcript():
        file = request.files.get("transcript")
        if not file or Path(file.filename or "").suffix.lower() != ".json":
            return jsonify({"error": "Choose a transcript JSON exported by this application."}), 400
        raw = file.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            return jsonify({"error": "Transcript imports must be under 2 MB."}), 413
        try:
            body = json.loads(raw)
            imported_meta = body.get("meeting", {}) if isinstance(body, dict) else {}
            if not isinstance(imported_meta, dict):
                raise ValueError()
            rows = body.get("segments") if isinstance(body, dict) else body
            if not isinstance(rows, list) or not 1 <= len(rows) <= 10000:
                raise ValueError()
            segments = []
            previous = 0
            for row in rows:
                start, end = float(row["start"]), float(row["end"])
                if not math.isfinite(start) or not math.isfinite(end) or start < previous or end < start or end > services.MAX_MINUTES * 60:
                    raise ValueError()
                text = row["text"]
                if not isinstance(text, str):
                    raise ValueError()
                segments.append({"start": start, "end": end, "text": text})
                previous = start
            if not any(s["text"].strip() for s in segments) or sum(len(s["text"]) for s in segments) > 500000:
                raise ValueError()
        except (ValueError, KeyError, TypeError, UnicodeDecodeError, OverflowError):
            return jsonify({"error": "Invalid transcript: use ordered segments with finite start/end times and text within the meeting limit."}), 400
        try:
            time_body = dict(imported_meta)
            # Old exports used created_at for the meeting date. Preserve that explicitly.
            time_body.setdefault("meeting_started_at", imported_meta.get("created_at"))
            for field in ("meeting_started_at", "timezone"):
                if request.form.get(field):
                    time_body[field] = request.form[field]
            started, zone = meeting_fields(time_body)
            meta = store.create(request.form.get("title") or str(imported_meta.get("title") or Path(file.filename).stem),
                                request.form.get("language", ""), request.form.get("report_language", "same"), "transcript")
            store.update(meta["id"], meeting_started_at=started, timezone=zone)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        store.write_json(meta["id"], "transcript.json", segments)
        store.write_text(meta["id"], "transcript.txt", services.transcript_to_text(segments))
        store.update(meta["id"], duration_seconds=max(s["end"] for s in segments), imported_transcript=True)
        processor.submit(meta["id"], transcribe=False, model=request.form.get("model") or None)
        return jsonify(public(store.load(meta["id"]))), 201

    @app.get("/api/sessions/<sid>")
    def get_session(sid):
        meta, err = get_or_404(sid)
        if err:
            return err
        out = public(meta)
        out["report"] = store.read_text(sid, "report.md")
        out["transcript"] = store.read_json(sid, "transcript.json")
        out["slides"] = store.read_json(sid, "slides.json")
        return jsonify(out)

    @app.patch("/api/sessions/<sid>")
    def rename_session(sid):
        meta, err = get_or_404(sid)
        if err:
            return err
        body = request.get_json(silent=True) or {}
        fields = {}
        if "title" in body:
            fields["title"] = str(body["title"]).strip()[:140] or meta["title"]
        if body.get("report_language") in REPORT_LANGUAGES:
            fields["report_language"] = body["report_language"]
        if "report" in body and isinstance(body["report"], str):
            store.write_text(sid, "report.md", body["report"])
        return jsonify(public(store.update(sid, **fields)))

    @app.delete("/api/sessions/<sid>")
    def delete_session(sid):
        with store._lock:
            meta, err = get_or_404(sid)
            if err:
                return err
            if meta["status"] in ("queued", "transcribing", "writing"):
                return jsonify({"error": "Wait until processing finishes before deleting."}), 409
            store.delete(sid)
        return jsonify({"deleted": sid})

    @app.post("/api/sessions/<sid>/chunk")
    def upload_chunk(sid):
        meta, err = get_or_404(sid)
        if err:
            return err
        try:
            seq = int(request.args.get("seq", ""))
            if seq < 0:
                raise ValueError()
        except ValueError:
            return jsonify({"error": "Missing chunk number."}), 400
        data = request.get_data(cache=False)
        if len(data) > CHUNK_LIMIT:
            return jsonify({"error": "Chunk too large."}), 413
        try:
            meta = store.append_chunk(sid, seq, data)
        except ValueError as exc:
            return jsonify({"error": str(exc), "expected": meta["chunks"]}), 409
        return jsonify({"chunks": meta["chunks"], "audio_bytes": meta["audio_bytes"]})

    @app.post("/api/sessions/<sid>/finish")
    def finish(sid):
        meta, err = get_or_404(sid)
        if err:
            return err
        if meta["status"] != "recording":
            return jsonify({"error": "This meeting has already been submitted."}), 409
        body = request.get_json(silent=True) or {}
        processor.submit(sid, model=body.get("model") or None)
        return jsonify(public(store.load(sid)))

    @app.post("/api/sessions/<sid>/retry")
    def retry(sid):
        meta, err = get_or_404(sid)
        if err:
            return err
        if meta["status"] in ("queued", "transcribing", "writing"):
            return jsonify({"error": "This meeting is already processing."}), 409
        body = request.get_json(silent=True) or {}
        only_report = bool(body.get("report_only")) and (store.dir(sid) / "transcript.json").exists()
        processor.submit(sid, transcribe=not only_report, model=body.get("model") or None)
        return jsonify(public(store.load(sid)))

    # downloads ----------------------------------------------------------------
    def slug(meta):
        return re.sub(r"[^A-Za-z0-9]+", "-", meta["title"]).strip("-").lower()[:60] or "meeting"

    @app.get("/api/sessions/<sid>/audio")
    def audio(sid):
        meta, err = get_or_404(sid)
        if err:
            return err
        path = store.audio_path(sid)
        if not path.exists():
            return jsonify({"error": "No audio stored."}), 404
        return send_file(path, as_attachment=request.args.get("download") == "1",
                         download_name=f"{slug(meta)}{path.suffix}", conditional=True)

    @app.get("/api/sessions/<sid>/transcript.txt")
    def transcript_txt(sid):
        meta, err = get_or_404(sid)
        if err:
            return err
        text = store.read_text(sid, "transcript.txt")
        if text is None:
            return jsonify({"error": "No transcript yet."}), 404
        return Response(text, mimetype="text/plain; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{slug(meta)}-transcript.txt"'})

    @app.get("/api/sessions/<sid>/report.md")
    def report_md(sid):
        meta, err = get_or_404(sid)
        if err:
            return err
        text = store.read_text(sid, "report.md")
        if text is None:
            return jsonify({"error": "No report yet."}), 404
        return Response(text, mimetype="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{slug(meta)}-report.md"'})

    @app.post("/api/sessions/<sid>/slides")
    def rebuild_slides(sid):
        meta, err = get_or_404(sid)
        if err:
            return err
        if not (store.dir(sid) / "report.md").exists():
            return jsonify({"error": "Write the report first."}), 409
        body = request.get_json(silent=True) or {}
        deck = processor.make_slides(sid, body.get("model") or None)
        return jsonify({"slides": deck})

    DOWNLOADS = {
        ("report", "md"): "text/markdown; charset=utf-8",
        ("report", "txt"): "text/plain; charset=utf-8",
        ("report", "html"): "text/html; charset=utf-8",
        ("report", "docx"): "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ("slides", "pptx"): "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ("slides", "json"): "application/json; charset=utf-8",
        ("transcript", "txt"): "text/plain; charset=utf-8",
        ("transcript", "docx"): "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ("transcript", "srt"): "application/x-subrip; charset=utf-8",
        ("transcript", "vtt"): "text/vtt; charset=utf-8",
        ("transcript", "json"): "application/json; charset=utf-8",
    }

    @app.get("/api/sessions/<sid>/download/<what>.<fmt>")
    def download(sid, what, fmt):
        meta, err = get_or_404(sid)
        if err:
            return err
        mime = DOWNLOADS.get((what, fmt))
        if not mime:
            return jsonify({"error": "That format is not available."}), 404
        meta_line = ", ".join(filter(None, [
            services.deck_subtitle(meta), f"report by {meta['model']}" if meta.get("model") else None]))
        if what == "report":
            md = store.read_text(sid, "report.md")
            if md is None:
                return jsonify({"error": "No report yet."}), 404
            data = {"md": lambda: md,
                    "txt": lambda: exports.md_to_text(md),
                    "html": lambda: exports.report_html(meta["title"], meta_line, md, meta["language"]),
                    "docx": lambda: exports.report_docx(meta["title"], meta_line, md)}[fmt]()
        elif what == "slides":
            deck = store.read_json(sid, "slides.json")
            if deck is None:
                if not (store.dir(sid) / "report.md").exists():
                    return jsonify({"error": "No report yet."}), 404
                deck = processor.make_slides(sid)
            data = exports.slides_pptx(deck) if fmt == "pptx" else json.dumps(deck, ensure_ascii=False, indent=2)
        else:
            segments = store.read_json(sid, "transcript.json")
            if segments is None:
                return jsonify({"error": "No transcript yet."}), 404
            data = {"txt": lambda: services.transcript_to_text(segments),
                    "docx": lambda: exports.transcript_docx(meta["title"], meta_line, segments),
                    "srt": lambda: exports.transcript_srt(segments),
                    "vtt": lambda: exports.transcript_vtt(segments),
                    "json": lambda: exports.transcript_json(meta, segments)}[fmt]()
        suffix = {"report": "report", "slides": "slides", "transcript": "transcript"}[what]
        name = f"{slug(meta)}-{suffix}.{fmt}"
        body = data.encode("utf-8") if isinstance(data, str) else data
        return Response(body, mimetype=mime, headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.errorhandler(413)
    def too_large(_e):
        return jsonify({"error": "That file is too large."}), 413

    return app


app = create_app() if os.environ.get("KIKAO_NO_AUTOAPP") != "1" else None

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    app.run(host="127.0.0.1", port=port, debug=os.environ.get("FLASK_DEBUG") == "1", threaded=True)
