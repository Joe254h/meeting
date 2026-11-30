"""Private Gradio ZeroGPU adapter; no paid inference fallback."""
import json
import math
import os
import threading
from quota_guard import require_gpu_quota


class GPUConnection:
    def __init__(self):
        self.space = os.environ.get("HF_MODEL_SPACE", "joe254h/icpac-rapporteur-gpu")
        self.token = os.environ.get("HF_TOKEN", "").strip()
        self._client = None
        self._lock = threading.Lock()

    def predict(self, endpoint, reservation, *args):
        require_gpu_quota(self.token, reservation)
        from gradio_client import Client
        with self._lock:
            if self._client is None:
                self._client = Client(self.space, token=self.token, verbose=False,
                                      analytics_enabled=False, download_files=False)
            try:
                return self._client.predict(*args, api_name=endpoint)
            except Exception as error:
                raise RuntimeError(f"Private GPU worker failed ({type(error).__name__}). Check its build, token, included quota and queue, then retry. Completed chunks are retained; no paid fallback was used.") from None


class GPUTranscriber:
    name = "hf_gpu"
    label = "Hugging Face ZeroGPU"
    model_name = "openai/whisper-large-v3-turbo"
    model_revision = "41f01f3fe87f28c78e2fbf8b568835947dd65ed9:batched-v1"
    key_name = "HF_TOKEN"
    parallel = False
    max_chunk_seconds = 300

    def __init__(self):
        self.connection = GPUConnection()

    @property
    def ready(self):
        return bool(self.connection.token)

    def transcribe(self, path, language, prompt=None):
        from gradio_client import handle_file
        from services import Segment
        result = json.loads(self.connection.predict("/transcribe", 90, handle_file(str(path)), language, prompt or ""))
        rows = result.get("segments")
        if not isinstance(rows, list) or len(rows) > 10000:
            raise RuntimeError("The GPU worker returned an invalid transcript.")
        out = []
        for row in rows:
            start, end, text = float(row["start"]), float(row["end"]), row["text"]
            if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end < start or end > 301 or not isinstance(text,str):
                raise RuntimeError("The GPU worker returned invalid timestamps.")
            out.append(Segment(start,end,text))
        return out


class GPUWriter:
    name = "hf_gpu"
    label = "Qwen on ZeroGPU"
    model = "Qwen/Qwen3-4B-Instruct-2507"
    bounded_context = True

    def __init__(self):
        self.connection = GPUConnection()

    @property
    def ready(self):
        return bool(self.connection.token)

    def write(self,messages,model=None):
        if model and model != self.model:
            raise RuntimeError("Choose Provider default; this GPU worker uses the configured Qwen model.")
        result = json.loads(self.connection.predict("/write",60,json.dumps(messages,ensure_ascii=False)))
        if result.get("truncated"):
            raise RuntimeError("The GPU report reached its output limit. Shorten the template and retry; the transcript is saved.")
        if not result.get("text", "").strip():
            raise RuntimeError("The GPU worker returned no report.")
        return result["text"].strip(),result.get("model",self.model)
