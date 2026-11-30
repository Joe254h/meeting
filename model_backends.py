"""Explicit local / private Space providers. Never falls back to a paid API."""
import os

import requests


class OllamaWriter:
    name = "ollama"
    label = "local Ollama"
    bounded_context = True

    def __init__(self):
        self.label = os.environ.get("LOCAL_MODEL_LABEL", "local Ollama")
        self.model = os.environ.get("OLLAMA_MODEL", "hf.co/unsloth/Qwen3-4B-Instruct-2507-GGUF:Q4_K_M")
        self.url = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1").rstrip("/")

    @property
    def ready(self):
        try:
            response = requests.get(self.url + "/models", timeout=(1, 2))
            return response.ok and any(m.get("id") == self.model for m in response.json().get("data", []))
        except (requests.RequestException, ValueError):
            return False

    def write(self, messages, model=None):
        response = requests.post(self.url + "/chat/completions", json={
            "model": model or self.model, "messages": messages,
            "temperature": .2, "max_tokens": 2400, "stream": False,
        }, timeout=(15, 900))
        if not response.ok:
            raise RuntimeError(f"Local model request failed ({response.status_code}). Check Ollama and its downloaded model; no paid provider was called.")
        body = response.json()
        if body.get("choices", [{}])[0].get("finish_reason") == "length":
            raise RuntimeError("The local model reached its output limit. Shorten the report template and retry.")
        text = body["choices"][0]["message"]["content"].strip()
        if not text:
            raise RuntimeError("The local model returned no text.")
        return text, body.get("model", model or self.model)


def reduce_transcript(writer, segments, progress):
    """Bounded summaries keep timestamps and facts without silently truncating meetings."""
    lines = []
    for s in segments:
        seconds = max(0, int(s["start"]))
        prefix = f"[{seconds // 60:02d}:{seconds % 60:02d}] "
        for i in range(0, len(s["text"]), 4900):
            lines.append(prefix + s["text"][i:i + 4900])
    blocks, current = [], ""
    for line in lines:
        # Split even a provider segment that contains an entire long transcript.
        for offset in range(0, len(line), 5000):
            piece = line[offset:offset + 5000]
            if current and len(current) + len(piece) > 5500:
                blocks.append(current); current = ""
            current += piece + "\n"
    if current:
        blocks.append(current)
    if len(blocks) <= 1:
        return current, False
    for round_no in range(4):
        summaries = []
        for index, block in enumerate(blocks):
            progress(f"Extracting meeting evidence {index + 1}/{len(blocks)} (pass {round_no + 1})")
            text, _ = writer.write([
                {"role": "system", "content": "Extract concise meeting evidence. Keep exact names, figures, dates, decisions, action owners, deadlines and source timestamps. Separate proposals from decisions. Never guess missing facts. Preserve English and Kiswahili meaning. Use at most 450 words. This is an intermediate evidence summary, not a final report."},
                {"role": "user", "content": block},
            ])
            summaries.append(text)
        combined = "\n\n".join(summaries)
        if len(combined) <= 9000:
            return combined, True
        blocks = [combined[i:i + 5500] for i in range(0, len(combined), 5500)]
    raise RuntimeError("The meeting evidence exceeds the local context budget after summarizing. Split the meeting into shorter sessions; no transcript was discarded.")
