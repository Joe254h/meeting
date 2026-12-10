"""ClaudeWriter against a stand-in for the Anthropic client: request shape, model choice,
stop reasons, fallbacks, error messages and a full report through the app."""

import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["KIKAO_NO_AUTOAPP"] = "1"

import services  # noqa: E402
from app import create_app  # noqa: E402
from claude_writer import ClaudeWriter  # noqa: E402

REPORT = "# Report\n\n## Decisions\n- Ship on Friday [00:05]"
SLIDES = json.dumps({"title": "T", "subtitle": "S", "slides": [{"title": "At a glance", "lead": "Ship on Friday.",
                                                               "bullets": ["Ship on Friday"]}]})


def block(kind, text=""):
    return SimpleNamespace(type=kind, text=text)


class FakeStream:
    def __init__(self, final):
        self.final = final

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.final


class FakeClient:
    """Mimics client.beta.messages.stream(...). Replies in order, or raises an exception."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self.stream))

    def stream(self, **request):
        self.requests.append(request)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return FakeStream(reply)


def final(text=REPORT, stop="end_turn", model="claude-opus-5-5", content=None):
    return SimpleNamespace(stop_reason=stop, model=model,
                           content=content if content is not None else [block("thinking"), block("text", text)])


def api_error(cls, code, kind):
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls("details from Anthropic", response=httpx2.Response(code, request=request),
               body={"type": "error", "error": {"type": kind, "message": "details from Anthropic"}})


MESSAGES = [{"role": "system", "content": "You are a meeting secretary."},
            {"role": "user", "content": "TRANSCRIPT\n[00:05] We ship on Friday."}]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "CLAUDE_REPORT_MODEL", "CLAUDE_REPORT_EFFORT", "CLAUDE_REPORT_MAX_TOKENS", "REPORT_PROVIDER"):
        monkeypatch.delenv(name, raising=False)


def test_request_lifts_system_prompt_and_streams_with_fallback():
    client = FakeClient(final())
    text, used = ClaudeWriter(client).write(MESSAGES)
    assert (text, used) == (REPORT, "claude-opus-5-5")
    req = client.requests[0]
    assert req["model"] == "claude-opus-5-5"
    assert req["system"] == "You are a meeting secretary."
    assert req["messages"] == [MESSAGES[1]]
    assert req["output_config"] == {"effort": "high"}
    assert req["max_tokens"] == 64000
    assert req["fallbacks"] == "default" and req["betas"] == ["server-side-fallback-2026-07-01"]
    # Parameters the current models reject must never be sent.
    assert not {"temperature", "top_p", "top_k", "thinking"} & set(req)


def test_haiku_gets_no_fallback_list(monkeypatch):
    monkeypatch.setenv("CLAUDE_REPORT_MODEL", "claude-haiku-5-5")
    client = FakeClient(final(model="claude-haiku-5-5"))
    ClaudeWriter(client).write(MESSAGES)
    assert "fallbacks" not in client.requests[0] and "betas" not in client.requests[0]


@pytest.mark.parametrize("asked, sent", [
    (None, "claude-opus-5-5"),
    ("", "claude-opus-5-5"),
    ("google/gemini-2.5-flash", "claude-opus-5-5"),      # left over from OpenRouter settings
    ("anthropic/claude-sonnet-4.5", "claude-opus-5-5"),
    ("claude-sonnet-5-5", "claude-sonnet-5-5"),
])
def test_only_claude_model_ids_are_used(asked, sent):
    client = FakeClient(final())
    ClaudeWriter(client).write(MESSAGES, asked)
    assert client.requests[0]["model"] == sent


def test_env_settings(monkeypatch):
    monkeypatch.setenv("CLAUDE_REPORT_MODEL", "claude-sonnet-5-5")
    monkeypatch.setenv("CLAUDE_REPORT_EFFORT", "MEDIUM")
    monkeypatch.setenv("CLAUDE_REPORT_MAX_TOKENS", "32000")
    client = FakeClient(final())
    ClaudeWriter(client).write(MESSAGES)
    req = client.requests[0]
    assert (req["model"], req["output_config"]["effort"], req["max_tokens"]) == ("claude-sonnet-5-5", "medium", 32000)
    monkeypatch.setenv("CLAUDE_REPORT_EFFORT", "extreme")
    assert ClaudeWriter(client).effort == "high"


def test_only_text_after_a_fallback_is_kept():
    content = [block("text", "Partial answer from the first mod"), block("fallback"),
               block("thinking"), block("text", "# Final"), block("text", "\n\nreport")]
    text, used = ClaudeWriter(FakeClient(final(content=content, model="claude-opus-5"))).write(MESSAGES)
    assert text == "# Final\n\nreport"
    assert used == "claude-opus-5"


def test_code_fences_are_removed():
    text, _ = ClaudeWriter(FakeClient(final("```markdown\n# Report\n```"))).write(MESSAGES)
    assert text == "# Report"


@pytest.mark.parametrize("stop, words", [("refusal", "declined"), ("max_tokens", "ran out of room")])
def test_unfinished_answers_are_errors(stop, words):
    with pytest.raises(RuntimeError, match=words):
        ClaudeWriter(FakeClient(final("half a rep", stop=stop))).write(MESSAGES)


def test_empty_answer_is_an_error():
    with pytest.raises(RuntimeError, match="empty"):
        ClaudeWriter(FakeClient(final(content=[block("thinking")]))).write(MESSAGES)


@pytest.mark.parametrize("error, words", [
    (api_error(anthropic.AuthenticationError, 401, "authentication_error"), "rejected the API key"),
    (api_error(anthropic.PaymentRequiredError, 402, "billing_error"), "needs credit"),
    (api_error(anthropic.NotFoundError, 404, "not_found_error"), "does not know the model"),
    (api_error(anthropic.RateLimitError, 429, "rate_limit_error"), "rate or monthly spend limit"),
    (api_error(anthropic.InternalServerError, 500, "api_error"), "temporary problem"),
    (api_error(anthropic.BadRequestError, 400, "invalid_request_error"), r"failed \(400\)"),
    (anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com")), "Could not reach"),
])
def test_errors_explain_what_to_do(error, words):
    with pytest.raises(RuntimeError, match=words):
        ClaudeWriter(FakeClient(error)).write(MESSAGES)


def test_missing_key_is_reported_before_any_request():
    writer = ClaudeWriter()
    assert writer.ready is False
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY is not set"):
        writer.write(MESSAGES)


def test_provider_choice(monkeypatch, tmp_path):
    store = services.Store(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    writer = services.Processor(store, transcriber=object()).writer
    assert type(writer).__name__ == "ClaudeWriter" and writer.ready
    monkeypatch.setenv("REPORT_PROVIDER", "openrouter")
    assert type(services.Processor(store, transcriber=object()).writer).__name__ == "OpenRouterWriter"
    monkeypatch.setenv("REPORT_PROVIDER", "anthropic")
    assert type(services.Processor(store, transcriber=object()).writer).__name__ == "ClaudeWriter"
    monkeypatch.delenv("REPORT_PROVIDER")
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert type(services.Processor(store, transcriber=object()).writer).__name__ == "OpenRouterWriter"


class NoTranscriber:
    name, ready, model = "none", True, "none"


def wait_done(client, sid):
    end = time.time() + 30
    while time.time() < end:
        s = client.get(f"/api/sessions/{sid}").get_json()
        if s["status"] in ("done", "error"):
            return s
        time.sleep(0.1)
    raise AssertionError("job did not finish")


def import_transcript(client):
    from io import BytesIO
    body = json.dumps({"segments": [{"start": 5, "end": 9, "text": "We ship on Friday."}]}).encode()
    r = client.post("/api/sessions/import-transcript", content_type="multipart/form-data",
                    data={"transcript": (BytesIO(body), "day5.json"), "language": "en", "title": "Day 5"})
    assert r.status_code == 201, r.data
    return r.get_json()["id"]


def test_report_and_slides_through_the_app(tmp_path):
    fake = FakeClient(final(REPORT), final(SLIDES))
    app = create_app(tmp_path / "data", transcriber=NoTranscriber(), writer=ClaudeWriter(fake))
    client = app.test_client()
    config = client.get("/api/config").get_json()["writer"]
    assert config["backend"] == "claude" and config["model"] == "claude-opus-5-5"
    assert [p["value"] for p in config["presets"]] == ["claude-sonnet-5-5", "claude-haiku-5-5"]
    # A model name saved while OpenRouter was in use must not break the first Claude report.
    client.put("/api/settings", json={"model": "google/gemini-2.5-flash"})
    s = wait_done(client, import_transcript(client))
    assert s["status"] == "done", s["error"]
    assert s["report"] == REPORT and s["model"] == "claude-opus-5-5"
    assert s["slides"]["slides"][0]["title"] == "At a glance"
    assert [r["model"] for r in fake.requests] == ["claude-opus-5-5", "claude-opus-5-5"]
    assert "We ship on Friday." in fake.requests[0]["messages"][0]["content"]


def test_a_cut_off_report_is_never_saved(tmp_path):
    fake = FakeClient(final("# Repo", stop="max_tokens"))
    app = create_app(tmp_path / "data", transcriber=NoTranscriber(), writer=ClaudeWriter(fake))
    client = app.test_client()
    s = wait_done(client, import_transcript(client))
    assert s["status"] == "error" and "ran out of room" in s["error"]
    assert s["report"] is None


def test_account_that_refuses_the_fallback_option_still_gets_reports():
    refused = api_error(anthropic.BadRequestError, 400, "invalid_request_error")
    client = FakeClient(refused, final(), final())
    writer = ClaudeWriter(client)
    assert writer.write(MESSAGES)[0] == REPORT
    assert "fallbacks" in client.requests[0] and "fallbacks" not in client.requests[1]
    writer.write(MESSAGES)  # later requests skip the option straight away
    assert len(client.requests) == 3 and "betas" not in client.requests[2]


def test_a_bad_request_without_the_fallback_option_is_not_retried():
    client = FakeClient(api_error(anthropic.BadRequestError, 400, "invalid_request_error"))
    with pytest.raises(RuntimeError, match=r"failed \(400\)"):
        ClaudeWriter(client).write(MESSAGES, "claude-haiku-5-5")
    assert len(client.requests) == 1
