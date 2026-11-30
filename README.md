# ICPAC Minutes: meeting recorder and report writer

ICPAC Minutes records a Microsoft Teams or Google Meet meeting from your browser for up to one hour. It transcribes the recording with Whisper in **English or Kiswahili**, then uses a configured LLM provider to write the report. Direct Groq and Gemini APIs, OpenRouter, local Ollama and an independently hosted private GPU worker are supported.

**Deployment:** see [DEPLOYMENT.md](DEPLOYMENT.md) for the Vercel frontend, persistent backend, authentication, backup and provider configuration. The whole Flask app must not be deployed as a Vercel Function. [OPERATING_PLAN.md](OPERATING_PLAN.md) explains model selection, costs and rollout.

## How it works

```
Meeting tab audio ─┐
                   ├─ mixed in the browser ─► 15-second chunks ─► server (audio.webm)
Your microphone  ──┘                                                   │
                                     ffmpeg: 16 kHz mono, 10-minute pieces
                                                                       │
                          OpenAI Whisper, language forced to en or sw ─┤
                                                                       │
                         OpenRouter LLM + your report template ─► report.md
```

- **Capture.** Press *Share meeting tab and start*, pick the Meet or Teams tab, and keep *Also share tab audio* on. Your microphone is mixed in so your own voice is included. The app doesn't join the call as a bot, so nobody needs to admit anything.
- **Safe for long meetings.** Audio goes to the server every 15 seconds. If the tab crashes, everything up to that point is kept, and the meeting shows a *Process what was recorded* button.
- **One-hour limit.** Recording stops by itself at 60 minutes (`MAX_RECORDING_MINUTES`).
- **Languages.** Only `en` and `sw` are accepted, and Whisper is told the language explicitly instead of guessing. The report can be written in the meeting's language, in English, or in Kiswahili.
- **Report format.** Open *Report settings* to edit the Markdown template. The model keeps your headings, order and tables. `{{title}}`, `{{date}}` and `{{language}}` are filled in for you. You can also choose the OpenRouter model there.
- **Report.** Rendered in the app, editable in place, and rewritable from the transcript.
- **Slides for skimming.** After the report, the AI makes a short deck: at a glance, key points, decisions, an action-items table, risks and next steps. Flip through it in the app with the arrow keys or full screen, or download it. *Update from report* rebuilds it after you edit the report.
- **Downloads.**
  - Report: Word (`.docx`), PDF, web page (`.html`), Markdown and plain text.
  - Slides: PowerPoint (`.pptx`) and PDF.
  - Transcript: Word, text, subtitles (`.srt`, `.vtt`) and JSON.
  - The original audio.
  - PDFs come from the browser's print dialog: choose *Save as PDF*.
- **Report settings.**
  - AI model: Fast (the `.env` default), Smart (`google/gemini-2.5-pro`), Best writing (`anthropic/claude-sonnet-4.5`) or any OpenRouter model name. Saved on the server for every report.
  - Vocabulary: names and terms passed to Whisper as a spelling hint and to the report writer.
  - Template: your report format.
  - Instructions: extra guidance for the AI, for example tone or length.
  - Header and footer: fixed text added word for word to every report.
- **Uploads.** You can also upload an existing recording up to 60 minutes long and 1 GB in size (MP3, M4A, WAV, WebM, MP4 and more). A longer file is refused before it uploads.
- **Speed.** The audio is cut into 10-minute pieces and all of them go to Whisper at the same time, so an hour-long meeting takes about as long as one 10-minute piece. Change this with `TRANSCRIBE_PARALLEL`.

## Keys you need

Transcription needs **one** of these:

| Provider | Model | Cost per hour of audio | Variable |
|---|---|---|---|
| Groq (recommended) | open-source Whisper large-v3 | free tier, then about $0.11 | `GROQ_API_KEY` |
| OpenAI | whisper-1 | about $0.36 | `OPENAI_API_KEY` |
| This computer | faster-whisper | free, slow without a GPU | `TRANSCRIBER=local` |

Reports are written through OpenRouter (`OPENROUTER_API_KEY`, `OPENROUTER_MODEL`). An hour-long report with a Flash-class model costs a cent or two.

When `GROQ_API_KEY` is set and `TRANSCRIBER` is empty, the app uses Groq.

To run Whisper on your own machine instead, set `TRANSCRIBER=local` and `pip install faster-whisper`. The model is downloaded from Hugging Face on first use.

| `LOCAL_WHISPER_MODEL` | Download | Kiswahili quality | Speed on a laptop CPU |
|---|---|---|---|
| `deepdml/faster-whisper-large-v3-turbo-ct2` (default) | about 1.6 GB | good | about as long as the meeting, or longer |
| `small` | about 0.5 GB | weak | faster than the meeting |

With an NVIDIA GPU, turbo runs many times faster than real time.

## Run locally

```bash
git clone https://github.com/Joe254h/meeting.git
cd meeting
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt -c constraints.txt
cp .env.example .env        # then paste your keys into .env
python -c "import secrets; print(secrets.token_urlsafe(32))"  # save as APP_ACCESS_TOKEN in .env
python app.py               # http://localhost:8000
```

ffmpeg comes with the Python packages (`imageio-ffmpeg`), so there's nothing extra to install. If ffmpeg is already on your PATH, that copy is used instead.

Open **http://localhost:8000 in Chrome or Edge**. Tab-audio capture only works in Chromium browsers, and only on `localhost` or over HTTPS.

### After updating the interface or recording code

Stop the existing server with Ctrl+C in its PowerShell window, run `python app.py`
again from `meeting-recorder`, then press Ctrl+F5 in the browser. Saving or extracting
an update ZIP does not restart the application. The `/health` endpoint identifies
this interface as `forecast-desk-audio-v2`. Static URLs include file versions to
avoid reusing an older CSS or JavaScript response.

The first load of this interface switches the previous theme to light. Later
theme choices remain saved. The recorder starts its audio engine during the
Record click and displays a live audio-signal status. A shared video without an
audio track is refused before creating a meeting. A silent shared tab can still
produce a valid but silent track: play speech and confirm **Meeting audio detected**.
If microphone access is denied, recording continues with shared audio only.

The browser always requires you to select the tab or screen and authorize audio
sharing. This cannot be enabled automatically. Use the meeting tab, rather than
this recording page, and enable **Also share tab audio** in the sharing dialog.

### Teams desktop app

The browser can capture audio only from one of its own tabs, or from the whole system on Windows. With the Teams desktop app, choose *Entire screen* and tick *Share system audio* (Windows only). On macOS, join Teams from the browser (teams.microsoft.com) instead.

## Deploy

```bash
docker build -t icpac-minutes .
docker run -p 127.0.0.1:8000:8000 --env-file .env -v icpac-minutes-data:/home/user/app/data icpac-minutes
```

Put it behind HTTPS, which screen capture requires. Keep a single gunicorn worker: one bounded worker queue runs inside that process and persists pending job records to the data volume. A required workspace access token protects all meeting APIs; everyone holding it shares the same trusted workspace. Individual accounts and per-user meeting ownership are not implemented. API keys remain server-side. Use `.dockerignore` to exclude secrets and recordings from images.

## Tests

```bash
pip install pytest
python -m pytest -q
```

The tests stub the OpenAI and OpenRouter calls and cover several cases: chunk ordering and retries, ffmpeg splitting with timestamp offsets, the English/Kiswahili restriction, the prompt contents, custom templates, report-only retries and error states.

## Privacy

Recordings, transcripts and reports are stored under `data/` on the server. The
configured transcription and report providers determine where inference happens.
Cloud providers receive the content needed for their stage. `TRANSCRIBER=local`
and `REPORT_PROVIDER=ollama` run inference on the application's own machine, with
no paid API fallback. Tell participants before recording and review generated drafts.

## Downloaded models and Hugging Face hosting

The hosted deployment is at https://huggingface.co/spaces/joe254h/icpac-rapporteur
and requires the owner's Hugging Face access. `Dockerfile.space` defaults to a CPU web application calling a separate private ZeroGPU worker for both inference stages. That worker must be deployed separately; its implementation is not included here. `README.space.md` describes its expected contract. Alternatively configure `TRANSCRIBER=groq` and `REPORT_PROVIDER=groq` or `gemini` to avoid maintaining that worker. The Ollama-compatible CPU mode starts the bundled llama.cpp server only when `REPORT_PROVIDER=ollama`.

To use the same provider locally, install faster-whisper and Ollama, download
`hf.co/unsloth/Qwen3-4B-Instruct-2507-GGUF:Q4_K_M`, then set in your server `.env`:

```dotenv
TRANSCRIBER=local
LOCAL_WHISPER_MODEL=deepdml/faster-whisper-large-v3-turbo-ct2
REPORT_PROVIDER=ollama
OLLAMA_BASE_URL=http://127.0.0.1:11434/v1
OLLAMA_MODEL=hf.co/unsloth/Qwen3-4B-Instruct-2507-GGUF:Q4_K_M
```

Restart the application after changing providers. Existing cloud model selections
do not override the configured local model. Long transcripts are summarized in
bounded stages before the final report; the original transcript is preserved.
This is an inference integration, not a new fine-tuned or independently validated
English/Kiswahili model. Review names, figures, decisions and action owners.

For an already transcribed meeting, download its **Transcript JSON** and select
that JSON under **Upload a file** in the target app. The app imports its timestamps
and text and generates a report without repeating speech recognition. It does not
include the original audio or turn a transcript import into an audio backup.

The default hosted configuration uses ephemeral storage. Configure and verify a durable `DATA_DIR` volume before using it as an archive. Use `backup_data.py` with the server stopped to create checksummed backups and test restoration. Existing laptop or Space data is not automatically migrated. Set the actual meeting date when uploading historical audio; imported transcript JSON retains its original meeting date and timezone.
