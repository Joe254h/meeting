"""Running on a host: the storage self-check, the warning when meetings would not survive a
restart, and the cookie key on Hugging Face Spaces."""

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["KIKAO_NO_AUTOAPP"] = "1"

import services  # noqa: E402
from app import create_app  # noqa: E402


class Fake:
    name, ready, model = "fake", True, "fake"

    def transcribe(self, *a, **k):
        return []

    def write(self, *a, **k):
        return "", "fake"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("APP_PASSWORD", "HOSTED", "HOSTED_EPHEMERAL", "SECRET_KEY", "SPACE_SIGNING_SECRET"):
        monkeypatch.delenv(name, raising=False)


def test_storage_check_appends_and_replaces_in_the_data_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(services.os.path, "ismount", lambda p: False)   # /tmp is its own disk on some machines
    result = services.storage_check(tmp_path)
    assert result["ok"] is True and result["error"] is None
    assert result["persistent"] is False          # a plain folder, not a mounted disk or bucket
    assert list(tmp_path.iterdir()) == []         # leaves nothing behind


def test_storage_check_reports_a_folder_it_cannot_write(tmp_path):
    blocked = tmp_path / "not-a-folder"
    blocked.write_text("x")
    result = services.storage_check(blocked)
    assert result["ok"] is False and result["error"]


def test_storage_check_sees_a_mounted_folder(tmp_path, monkeypatch):
    mounted = tmp_path / "bucket"
    (mounted / "rapporteur").mkdir(parents=True)
    monkeypatch.setattr(services.os.path, "ismount", lambda p: Path(p) == mounted)
    assert services.storage_check(mounted)["persistent"] is True
    assert services.storage_check(mounted / "rapporteur")["persistent"] is True


def test_health_reports_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(services.os.path, "ismount", lambda p: False)
    client = create_app(tmp_path / "data", transcriber=Fake(), writer=Fake()).test_client()
    storage = client.get("/health").get_json()["storage"]
    assert storage == {"ok": True, "persistent": False, "error": None}


def login(client):
    assert client.post("/login", data={"password": "pw"}).status_code == 302


def test_hosted_without_persistent_storage_warns_on_the_page(tmp_path, monkeypatch):
    monkeypatch.setattr(services.os.path, "ismount", lambda p: False)
    monkeypatch.setenv("HOSTED", "1")
    monkeypatch.setenv("APP_PASSWORD", "pw")
    client = create_app(tmp_path / "data", transcriber=Fake(), writer=Fake()).test_client()
    login(client)
    page = client.get("/").get_data(as_text=True)
    assert "not kept" in page and "storage bucket" in page


def test_hosted_with_a_mounted_bucket_shows_no_warning(tmp_path, monkeypatch):
    monkeypatch.setenv("HOSTED", "1")
    monkeypatch.setenv("APP_PASSWORD", "pw")
    monkeypatch.setattr(services.os.path, "ismount", lambda p: Path(p) == tmp_path / "data")
    client = create_app(tmp_path / "data", transcriber=Fake(), writer=Fake()).test_client()
    login(client)
    assert "not kept" not in client.get("/").get_data(as_text=True)


def test_laptop_use_shows_no_warning(tmp_path):
    client = create_app(tmp_path / "data", transcriber=Fake(), writer=Fake()).test_client()
    assert "not kept" not in client.get("/").get_data(as_text=True)


def test_space_signing_secret_signs_the_cookie_when_no_secret_key_is_set(tmp_path, monkeypatch):
    monkeypatch.setenv("SPACE_SIGNING_SECRET", "space-secret")
    app = create_app(tmp_path / "data", transcriber=Fake(), writer=Fake())
    assert app.secret_key == "space-secret"
    assert not (tmp_path / "data" / ".secret_key").exists()
    monkeypatch.setenv("SECRET_KEY", "mine")
    assert create_app(tmp_path / "data", transcriber=Fake(), writer=Fake()).secret_key == "mine"
