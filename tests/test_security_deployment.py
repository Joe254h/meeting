import io
import json
import os
import time
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

os.environ["KIKAO_NO_AUTOAPP"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app
import services
import exports
import build_frontend

TOKEN = "test-workspace-secret-" + "x" * 32
AUTH = {"Authorization": "Bearer " + TOKEN}


class Transcriber:
    name = "fake"
    ready = True
    model = "fake"


class Writer:
    ready = True
    model = "fake"

    def write(self, messages, model=None):
        return "# Report\n\n## Decisions\n- Review the maps.", "fake"


@pytest.fixture
def secured(tmp_path):
    app = create_app(tmp_path / "data", Transcriber(), Writer(), access_token=TOKEN)
    return app, app.test_client()


def create(client):
    return client.post("/api/sessions", json={"language": "en"}, headers=AUTH).json["id"]


def test_production_requires_secret(tmp_path, monkeypatch):
    monkeypatch.delenv("APP_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("ALLOW_UNAUTHENTICATED_LOCAL", raising=False)
    with pytest.raises(RuntimeError, match="APP_ACCESS_TOKEN"):
        create_app(tmp_path, Transcriber(), Writer())


def test_api_auth_and_cors(secured, monkeypatch):
    app, client = secured
    assert client.get("/api/sessions").status_code == 401
    assert client.get("/api/sessions", headers=AUTH).status_code == 200
    assert client.get("/api/sessions", headers={**AUTH, "Origin": "https://evil.example"}).status_code == 403


def test_allowed_frontend_preflight(tmp_path, monkeypatch):
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://meetings.example")
    app = create_app(tmp_path, Transcriber(), Writer(), access_token=TOKEN)
    response = app.test_client().options("/api/sessions", headers={"Origin": "https://meetings.example"})
    assert response.status_code == 204
    assert response.headers["Access-Control-Allow-Origin"] == "https://meetings.example"
    assert "Authorization" in response.headers["Access-Control-Allow-Headers"]


def test_scoped_media_links_do_not_authorize_api_or_other_meetings(secured):
    app, client = secured
    first, second = create(client), create(client)
    store = app.extensions["kikao"]["store"]
    store.write_text(first, "report.md", "Safe report")
    token = client.get(f"/api/sessions/{first}", headers=AUTH).json["media_token"]
    assert client.get(f"/api/sessions/{first}/download/report.html?access={token}").status_code == 200
    assert client.get(f"/api/sessions/{first}?access={token}").status_code == 401
    assert client.get(f"/api/sessions/{second}/audio?access={token}").status_code == 401
    assert client.delete(f"/api/sessions/{first}?access={token}").status_code == 401
    assert client.get(f"/api/sessions/{first}/audio?access=invalid").status_code == 401


def test_html_exports_remove_active_content_and_keep_tables():
    raw = '<script>alert(1)</script><img src=x onerror="alert(2)"><a href="javascript:alert(3)">bad</a>\n\n| A | B |\n|---|---|\n| X | Y |'
    rendered = exports.report_html("Report", "", raw)
    assert "<script" not in rendered and "onerror" not in rendered and "javascript:" not in rendered
    assert "<table>" in rendered and "<td>X</td>" in rendered


@pytest.mark.parametrize("path,body", [("/api/sessions", {"language":"en", "title":12}),
    ("/api/template", ["bad"]), ("/api/template", {"template":None})])
def test_malformed_json_is_a_controlled_error(secured, path, body):
    _, client = secured
    response = client.open(path, method="POST" if path.endswith("sessions") else "PUT", json=body, headers=AUTH)
    assert response.status_code == 400 and response.is_json


def test_chunk_limits_are_enforced_before_persistence(secured, monkeypatch):
    app, client = secured
    sid = create(client)
    assert client.post(f"/api/sessions/{sid}/chunk?seq=-1", data=b"x", headers=AUTH).status_code == 400
    assert client.post(f"/api/sessions/{sid}/chunk?seq=0", data=b"x"*(8*1024*1024+1), headers=AUTH).status_code == 413
    monkeypatch.setenv("MAX_SESSION_MB", "1")
    assert client.post(f"/api/sessions/{sid}/chunk?seq=0", data=b"x"*700000, headers=AUTH).status_code == 200
    assert client.post(f"/api/sessions/{sid}/chunk?seq=1", data=b"x"*700000, headers=AUTH).status_code == 413
    assert app.extensions["kikao"]["store"].load(sid)["chunks"] == 1


def test_queued_delete_and_duplicate_submit_are_blocked(secured):
    app, client = secured
    sid = create(client)
    processor = app.extensions["kikao"]["processor"]
    processor._worker = object()  # Hold queued work deterministically.
    processor.submit(sid)
    assert client.delete(f"/api/sessions/{sid}", headers=AUTH).status_code == 409
    with pytest.raises(services.JobBusyError):
        processor.submit(sid)


def test_queue_is_bounded(secured, monkeypatch):
    app, client = secured
    processor = app.extensions["kikao"]["processor"]
    processor._worker = object()
    processor._jobs.maxsize = 1
    processor.submit(create(client))
    with pytest.raises(services.QueueLimitError):
        processor.submit(create(client))


def test_import_preserves_historical_metadata_and_unknown_dates(secured):
    app, client = secured
    app.extensions["kikao"]["processor"].submit = lambda *a, **k: None
    old = 946684800
    payload = {"meeting":{"title":"Historic", "created_at":old}, "segments":[{"start":0,"end":1,"text":"Next Friday."}]}
    response = client.post("/api/sessions/import-transcript", data={"language":"en", "transcript":(io.BytesIO(json.dumps(payload).encode()),"old.json")}, headers=AUTH)
    assert response.status_code == 201
    assert response.json["meeting_started_at"] == old and response.json["title"] == "Historic"
    assert services.meeting_date(response.json) == "01 January 2000"
    unknown = {**response.json, "meeting_started_at":None}
    assert "Never resolve relative dates" in services.build_messages(unknown,"{{date}}","Next Friday")[0]["content"]


def test_persisted_jobs_resume_after_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("GENERATE_AI_SLIDES", "0")
    store = services.Store(tmp_path)
    meta = store.create("Old", "en", "same", "transcript")
    sid = meta["id"]
    store.write_json(sid,"transcript.json",[{"start":0,"end":1,"text":"Review maps."}])
    store.write_json(sid,"job.json",{"transcribe":False,"model":None})
    processor = services.Processor(store, Transcriber(), Writer())
    processor.recover()
    end = time.monotonic() + 5
    while time.monotonic() < end and store.load(sid)["status"] != "done":
        time.sleep(.02)
    assert store.load(sid)["status"] == "done"
    processor._jobs.join()
    assert not (store.dir(sid)/"job.json").exists()


def test_ffmpeg_timeout_is_actionable(monkeypatch):
    def timeout(*a, **k):
        raise services.subprocess.TimeoutExpired("ffmpeg", 1)
    monkeypatch.setattr(services.subprocess, "run", timeout)
    with pytest.raises(RuntimeError, match="timed out"):
        services.run_ffmpeg(["ffmpeg"])


def test_frontend_build_contains_only_public_assets(tmp_path, monkeypatch):
    monkeypatch.setenv("MEETING_API_BASE", "https://backend.example")
    monkeypatch.setattr(build_frontend, "ROOT", tmp_path)
    root = Path(__file__).resolve().parents[1]
    import shutil
    shutil.copytree(root/"templates", tmp_path/"templates")
    shutil.copytree(root/"static", tmp_path/"static")
    (tmp_path/".env").write_text("secret-marker")
    output = build_frontend.build()
    assert "https://backend.example" in (output/"runtime-config.js").read_text()
    assert (output/"index.html").exists() and not (output/".env").exists()
    assert not (output/"app.py").exists()


@pytest.mark.parametrize("provider,model,endpoint", [
    ("groq", "openai/gpt-oss-120b", "https://api.groq.com/openai/v1/chat/completions"),
    ("gemini", "gemini-3.5-flash-lite", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions")])
def test_direct_report_providers_use_correct_endpoint_and_ignore_legacy_model(tmp_path, monkeypatch, provider, model, endpoint):
    monkeypatch.setenv("REPORT_PROVIDER", provider)
    monkeypatch.setenv("GROQ_API_KEY", "fake-groq-key")
    monkeypatch.setenv("GEMINI_API_KEY", "fake-gemini-key")
    calls=[]
    class Response:
        ok=True
        status_code=200
        def json(self):
            return {"model":model,"usage":{"prompt_tokens":20,"completion_tokens":10},
                    "choices":[{"finish_reason":"stop","message":{"content":"# Minutes"}}]}
    def post(url, **kwargs):
        calls.append((url,kwargs))
        return Response()
    monkeypatch.setattr(services.requests,"post",post)
    store=services.Store(tmp_path)
    store.set_settings({"model":"google/old-openrouter-model"})
    processor=services.Processor(store,transcriber=Transcriber())
    used=processor._model(None)
    text, actual=processor.writer.write([{"role":"user","content":"Evidence"}],used)
    assert actual==model and text=="# Minutes"
    assert calls[0][0]==endpoint and calls[0][1]["json"]["model"]==model
    if provider=="groq":
        assert calls[0][1]["json"]["reasoning_effort"]=="low"
        assert calls[0][1]["json"]["max_completion_tokens"]==6000
    assert processor.writer.last_usage["completion_tokens"]==10


def test_backup_restore_and_checksum_validation(tmp_path):
    from backup_data import backup, restore
    data=tmp_path/"source"
    (data/"sessions"/"abc").mkdir(parents=True)
    (data/"sessions"/"abc"/"audio.webm").write_bytes(b"saved-audio")
    (data/"settings.json").write_text('{"model":"test"}')
    archive=tmp_path/"backup.tar.gz"
    backup(data,archive)
    restored=tmp_path/"restored"
    restore(archive,restored)
    assert (restored/"sessions"/"abc"/"audio.webm").read_bytes()==b"saved-audio"
    assert (restored/"settings.json").read_text()=='{"model":"test"}'
    with pytest.raises(ValueError, match="empty"):
        restore(archive,restored)


def test_restore_rejects_path_traversal(tmp_path):
    import tarfile
    from backup_data import restore
    archive=tmp_path/"unsafe.tar.gz"
    with tarfile.open(archive,"w:gz") as target:
        for name, content in [("manifest.json",b'{}'),("data/../../escape",b'x')]:
            info=tarfile.TarInfo(name); info.size=len(content)
            target.addfile(info,io.BytesIO(content))
    with pytest.raises(ValueError,match="Unsafe"):
        restore(archive,tmp_path/"restored")
    assert not (tmp_path/"escape").exists()
