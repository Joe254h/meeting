#!/bin/sh
set -eu
if [ "${REPORT_PROVIDER:-ollama}" != "ollama" ]; then
  exec gunicorn --bind "0.0.0.0:${PORT:-7860}" --workers 1 --threads 8 --timeout 1800 app:app
fi
# Both processes remain inside the same CPU Basic Space. No external inference API.
/app/llama-server \
  -hf unsloth/Qwen3-4B-Instruct-2507-GGUF:Q4_K_M \
  --alias local-qwen --host 127.0.0.1 --port 8081 \
  -c 12288 -t 2 --parallel 1 --n-gpu-layers 0 &
llm_pid=$!
trap 'kill "$llm_pid" 2>/dev/null || true' EXIT INT TERM
gunicorn --bind "0.0.0.0:${PORT:-7860}" --workers 1 --threads 8 --timeout 1800 app:app &
web_pid=$!
while kill -0 "$llm_pid" 2>/dev/null && kill -0 "$web_pid" 2>/dev/null; do sleep 5; done
kill "$web_pid" 2>/dev/null || true
exit 1
