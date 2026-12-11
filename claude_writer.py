"""Report writing with Claude through the official Anthropic SDK (REPORT_PROVIDER=claude).

Claude reads text only, so transcription still goes through Groq, OpenAI or local Whisper.
The whole transcript fits in one request (1M-token context), so nothing is summarised first.
"""

from __future__ import annotations

import os
import re

DEFAULT_MODEL = "claude-opus-5-5"
# Shown as choices under Report settings, AI model.
PRESETS = [
    {"value": "claude-sonnet-5-5", "title": "Balanced",
     "hint": "Claude Sonnet 5.5. Very good reports for about half the cost of Opus."},
    {"value": "claude-haiku-5-5", "title": "Cheapest",
     "hint": "Claude Haiku 5.5. Fast and very cheap; check decisions and owners carefully."},
]
# Haiku has no server-side fallback, and a fallback list makes its request fail.
_NO_FALLBACK = ("claude-haiku-",)
_MODEL_ID = re.compile(r"^claude-[a-z0-9.-]+$")
_EFFORTS = ("low", "medium", "high", "xhigh", "max")


class ClaudeWriter:
    name = "claude"
    label = "Claude"
    key_name = "ANTHROPIC_API_KEY"
    presets = PRESETS

    def __init__(self, client=None):
        self.api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        self.model = os.environ.get("CLAUDE_REPORT_MODEL", "").strip() or DEFAULT_MODEL
        effort = os.environ.get("CLAUDE_REPORT_EFFORT", "high").strip().lower()
        self.effort = effort if effort in _EFFORTS else "high"
        # Room for thinking plus a long report. Billing is for tokens actually used.
        self.max_tokens = int(os.environ.get("CLAUDE_REPORT_MAX_TOKENS", "64000"))
        self._client = client
        self._fallbacks_ok = True  # turned off if this account's requests reject the fallback option

    @property
    def ready(self) -> bool:
        return bool(self.api_key) or self._client is not None

    def _pick(self, model: str | None) -> str:
        """Use a Claude model ID; ignore leftovers such as an OpenRouter name saved in settings."""
        model = (model or "").strip()
        return model if _MODEL_ID.match(model) else self.model

    def client(self):
        if self._client is None:
            if not self.api_key:
                raise RuntimeError("ANTHROPIC_API_KEY is not set. Add it to .env on this computer, or to the "
                                   "server's secret settings when hosted, then restart the app and press Retry report.")
            import anthropic
            self._client = anthropic.Anthropic(api_key=self.api_key)
        return self._client

    def _send(self, request: dict):
        # Streaming keeps long reports clear of HTTP timeouts.
        with self.client().beta.messages.stream(**request) as stream:
            return stream.get_final_message()

    def write(self, messages: list[dict], model: str | None = None) -> tuple[str, str]:
        import anthropic

        model = self._pick(model)
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        turns = [{"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"]
        request = {
            "model": model,
            "max_tokens": self.max_tokens,
            "system": system,
            "messages": turns,
            "output_config": {"effort": self.effort},
        }
        if self._fallbacks_ok and not model.startswith(_NO_FALLBACK):
            # If a safety check declines the request, the API retries it on Anthropic's
            # recommended fallback model in the same call.
            request["betas"] = ["server-side-fallback-2026-07-01"]
            request["fallbacks"] = "default"
        try:
            try:
                final = self._send(request)
            except anthropic.BadRequestError:
                if "fallbacks" not in request:
                    raise
                # The fallback option is a beta; if this account refuses it, write without it.
                # A rejected request is not billed, so trying once more costs nothing.
                request.pop("betas"), request.pop("fallbacks")
                final = self._send(request)
                self._fallbacks_ok = False
        except anthropic.AuthenticationError:
            raise RuntimeError("Anthropic rejected the API key. Create a new key at platform.claude.com, put it in "
                               "ANTHROPIC_API_KEY, restart the app and press Retry report.") from None
        except anthropic.PermissionDeniedError as e:
            raise RuntimeError(f"This Anthropic key is not allowed to use {model}: {e.message}") from None
        except anthropic.NotFoundError:
            raise RuntimeError(f"Anthropic does not know the model \"{model}\". Pick another under Report settings, "
                               "AI model, then press Retry report.") from None
        except anthropic.RateLimitError as e:
            raise RuntimeError("Anthropic's rate or monthly spend limit was reached. Wait a few minutes, or raise the "
                               f"limit in the Claude Console, then press Retry report. Details: {e.message}") from None
        except anthropic.APIStatusError as e:
            if e.status_code == 402 or getattr(e, "type", None) == "billing_error":
                raise RuntimeError("Your Anthropic account needs credit. Add some under Billing in the Claude Console, "
                                   f"then press Retry report. Details: {e.message}") from None
            if e.status_code >= 500:
                raise RuntimeError(f"Anthropic had a temporary problem ({e.status_code}). Press Retry report "
                                   "in a few minutes.") from None
            raise RuntimeError(f"Anthropic request failed ({e.status_code}): {e.message}") from None
        except anthropic.APIConnectionError:
            raise RuntimeError("Could not reach Anthropic. Check the internet connection and press Retry report.") from None

        if final.stop_reason == "refusal":
            raise RuntimeError("Claude declined to write this report. Check the transcript, or choose another model "
                               "under Report settings, then press Retry report.")
        if final.stop_reason == "max_tokens":
            raise RuntimeError("Claude ran out of room before finishing, so no partial report was saved. Raise "
                               "CLAUDE_REPORT_MAX_TOKENS or lower CLAUDE_REPORT_EFFORT, then press Retry report.")
        # After a fallback the content can start with the declined model's partial text;
        # only the text after the last fallback marker belongs to the finished answer.
        blocks = list(final.content)
        last_switch = max((i for i, b in enumerate(blocks) if b.type == "fallback"), default=-1)
        text = "".join(b.text for b in blocks[last_switch + 1:] if b.type == "text").strip()
        if text.startswith("```"):
            text = text.strip("`").removeprefix("markdown").strip()
        if not text:
            raise RuntimeError("Claude returned an empty report. Press Retry report.")
        return text, final.model
