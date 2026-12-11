"""Team-password sign-in: what is open, what is locked, and how sign-in behaves."""

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["KIKAO_NO_AUTOAPP"] = "1"

from app import create_app  # noqa: E402


class Fake:
    name, ready, model, label = "fake", True, "fake", "fake"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("APP_PASSWORD", "HOSTED", "SECRET_KEY"):
        monkeypatch.delenv(name, raising=False)


def make(tmp_path, monkeypatch, password=None, hosted=False):
    if password is not None:
        monkeypatch.setenv("APP_PASSWORD", password)
    if hosted:
        monkeypatch.setenv("HOSTED", "1")
    return create_app(tmp_path / "data", transcriber=Fake(), writer=Fake()).test_client()


def sign_in(client, password, next_path="/"):
    return client.post(f"/login?next={next_path}", data={"password": password})


def test_no_password_on_a_laptop_means_no_sign_in(tmp_path, monkeypatch):
    client = make(tmp_path, monkeypatch)
    assert client.get("/").status_code == 200
    assert b"Sign out" not in client.get("/").data
    assert client.get("/api/sessions").status_code == 200
    assert client.get("/login").status_code == 302


def test_everything_but_health_and_static_needs_the_password(tmp_path, monkeypatch):
    client = make(tmp_path, monkeypatch, "correct horse")
    r = client.get("/")
    assert r.status_code == 302 and r.headers["Location"].startswith("/login?next=/")
    for path in ("/api/sessions", "/api/config", "/api/settings", "/api/sessions/0123456789ab/audio",
                 "/api/sessions/0123456789ab/download/report.docx"):
        r = client.get(path)
        assert r.status_code == 401, path
        assert r.get_json()["login"] is True
    assert client.post("/api/sessions", json={"language": "en"}).status_code == 401
    assert client.get("/health").status_code == 200
    assert client.get("/static/js/app.js").status_code == 200
    page = client.get("/login")
    assert page.status_code == 200 and b"Team password" in page.data


def test_sign_in_and_out(tmp_path, monkeypatch):
    client = make(tmp_path, monkeypatch, "correct horse")
    r = sign_in(client, "wrong")
    assert r.status_code == 401 and b"not right" in r.data
    r = sign_in(client, "correct horse", "/")
    assert r.status_code == 302 and r.headers["Location"] == "/"
    assert client.get("/api/sessions").status_code == 200
    home = client.get("/")
    assert home.status_code == 200 and b"Sign out" in home.data
    assert client.post("/logout").status_code == 302
    assert client.get("/api/sessions").status_code == 401


@pytest.mark.parametrize("target", ["//evil.example", "https://evil.example", "/\\evil.example"])
def test_sign_in_never_redirects_off_site(tmp_path, monkeypatch, target):
    client = make(tmp_path, monkeypatch, "pw")
    r = client.post("/login", query_string={"next": target}, data={"password": "pw"})
    assert r.headers["Location"] == "/"


def test_wrong_passwords_are_limited(tmp_path, monkeypatch):
    client = make(tmp_path, monkeypatch, "pw")
    for _ in range(10):
        assert sign_in(client, "nope").status_code == 401
    assert sign_in(client, "pw").status_code == 429
    assert client.get("/api/sessions").status_code == 401


def test_changing_the_password_signs_everyone_out(tmp_path, monkeypatch):
    client = make(tmp_path, monkeypatch, "old")
    sign_in(client, "old")
    cookie = client.get_cookie("rapporteur_session")
    assert cookie is not None
    monkeypatch.setenv("APP_PASSWORD", "new")
    fresh = create_app(tmp_path / "data", transcriber=Fake(), writer=Fake()).test_client()
    fresh.set_cookie("rapporteur_session", cookie.value)
    assert fresh.get("/api/sessions").status_code == 401


def test_sign_in_survives_a_restart(tmp_path, monkeypatch):
    client = make(tmp_path, monkeypatch, "pw")
    sign_in(client, "pw")
    cookie = client.get_cookie("rapporteur_session")
    again = create_app(tmp_path / "data", transcriber=Fake(), writer=Fake()).test_client()
    again.set_cookie("rapporteur_session", cookie.value)
    assert again.get("/api/sessions").status_code == 200
    assert (tmp_path / "data" / ".secret_key").exists()


def test_hosted_without_a_password_stays_locked(tmp_path, monkeypatch):
    client = make(tmp_path, monkeypatch, hosted=True)
    assert client.get("/").status_code == 503
    r = client.get("/api/sessions")
    assert r.status_code == 503 and "APP_PASSWORD" in r.get_json()["error"]
    assert client.get("/health").status_code == 200


def test_hosted_cookie_is_https_only_and_long_lived(tmp_path, monkeypatch):
    client = make(tmp_path, monkeypatch, "pw", hosted=True)
    r = client.post("/login?next=/", data={"password": "pw"}, base_url="https://rapporteur.example",
                    headers={"X-Forwarded-Proto": "https"})
    header = r.headers["Set-Cookie"]
    assert "Secure" in header and "HttpOnly" in header and "SameSite=Lax" in header and "Expires=" in header


def test_spaces_around_the_password_setting_are_ignored(tmp_path, monkeypatch):
    client = make(tmp_path, monkeypatch, "  team pass \n")
    assert sign_in(client, "team pass").status_code == 302
