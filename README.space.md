---
title: ICPAC Rapporteur
emoji: 🎙️
colorFrom: green
colorTo: yellow
sdk: docker
app_port: 7860
startup_duration_timeout: 30m
pinned: false
---

# ICPAC Rapporteur

Private evaluation app for English and Kiswahili meetings. Records or accepts audio,
transcribes it through a private Whisper Large-v3 Turbo ZeroGPU worker, and writes
reviewable reports with Qwen3-4B-Instruct-2507. Slides derive from the saved report.

The website runs on CPU Basic (2 vCPU, 16 GB RAM). The separate private Gradio Space
`joe254h/icpac-rapporteur-gpu` uses standard ZeroGPU hardware. No OpenRouter, Groq or
OpenAI API calls and no paid hardware fallback. PRO's included GPU quota is shared
with other ZeroGPU apps. Both services check the included quota before calls and
pause if it cannot be verified or is low. Completed five-minute chunks are reused
on retry. GPU speed must be measured on representative recordings.

Add `HF_TOKEN` to the secrets of both Spaces. It needs read access to the private
GPU Space and "Billing > Read billing usage and payment method status" so quota
can be checked. It does not need repository write permissions. Never commit tokens.
Missing or insufficient credentials leave GPU processing unavailable.

Also set a random `APP_ACCESS_TOKEN` of at least 32 characters in the web Space's secrets. This grants access to the entire trusted-team workspace. For a Vercel frontend, set `ALLOWED_ORIGINS` to its exact HTTPS origin. The frontend never receives `HF_TOKEN` or inference provider keys. A Hugging Face-private web Space cannot be called directly by arbitrary Vercel visitors through this configuration: keep it private with a separately authenticated gateway, or deliberately expose only the token-protected web API. The model worker can remain private. See `DEPLOYMENT.md` before changing hosting visibility.

The separate GPU worker must expose `/transcribe(audio, language, prompt)` returning JSON with `segments: [{start,end,text}]` for a maximum five-minute clip, and `/write(messages_json)` returning JSON with `text`, `model`, and `truncated`. Both must enforce authentication and input limits. Deploy its audited source separately; this repository contains only the client adapter. For a reproducible deployment entirely from this repository, use the direct Groq/Gemini APIs instead.

**Storage:** this evaluation Space uses ephemeral disk. Export important recordings,
transcripts and reports before restarting, rebuilding or allowing the Space to sleep.
The original laptop app and its saved meetings are separate and remain unchanged.
Durable storage must be configured before relying on this as a meeting archive.
Set `DATA_DIR` to the durable volume path, verify append/atomic replacement support, and set `HOSTED_EPHEMERAL=0` only after a restart/restore check. The web Dockerfile defaults to a 60-minute recording limit; override `MAX_RECORDING_MINUTES` intentionally on both backend and Vercel build if longer meetings are required.

**Recording:** use Chrome/Edge with tab audio enabled. If the embedded Space blocks
screen capture, open the application in its own browser tab or upload the recording.
Tell participants before recording. Review generated names, numbers and decisions.

Models: https://huggingface.co/openai/whisper-large-v3-turbo and
https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507.
