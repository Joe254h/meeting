# ICPAC Minutes: meeting recorder and report writer

ICPAC Minutes records a Microsoft Teams or Google Meet meeting from your browser for up to one hour. It transcribes the recording with OpenAI Whisper in **English or Kiswahili**, then has an LLM on OpenRouter turn the transcript into a report in your chosen format.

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
- **Slides shown in the meeting.** Open a meeting and use *Add slides* to attach the PowerPoint (`.pptx`) or PDF decks that were presented, up to 20 files of 100 MB each. Their text is read when they are uploaded, including tables, chart values and speaker notes, and the app tells you how many words it read. The report writer then uses the slides as reference: for the spelling of names, places and technical terms, and for figures and titles, marked *(slides)*. Decisions, action items, owners and attendees still come only from the transcript, and where a spoken figure and a slide differ the report gives both. If you add slides after the report is written, *Rewrite report* uses them. Scanned decks that are only pictures have no text to read: upload the original `.pptx` or export the slides from PowerPoint as PDF. Older `.ppt` files need to be saved as `.pptx` first.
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

Reports are written by **Claude** when `ANTHROPIC_API_KEY` is set (or `REPORT_PROVIDER=claude`). Claude reads the whole transcript in one request, so long meetings are not summarised in pieces first. Claude takes text only, so a transcription provider above is still needed.

| `CLAUDE_REPORT_MODEL` | Use it for |
|---|---|
| `claude-opus-5-5` (default) | the most accurate reports |
| `claude-sonnet-5-5` | very good reports for about half the cost |
| `claude-haiku-5-5` | the cheapest; check decisions and owners carefully |

`CLAUDE_REPORT_EFFORT` (`low` to `max`, default `high`) sets how hard Claude thinks before writing. The model can also be changed under *Report settings*. After adding the key, run `python check_claude.py`: it sends one tiny request and says whether the key, credit and model work.

OpenRouter still works (`REPORT_PROVIDER=openrouter`, `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`).

When `GROQ_API_KEY` is set and `TRANSCRIBER` is empty, the app uses Groq.

To run Whisper on your own machine instead, set `TRANSCRIBER=local` and `pip install faster-whisper`. The model is downloaded from Hugging Face on first use.

| `LOCAL_WHISPER_MODEL` | Download | Kiswahili quality | Speed on a laptop CPU |
|---|---|---|---|
| `deepdml/faster-whisper-large-v3-turbo-ct2` (default) | about 1.6 GB | good | about as long as the meeting, or longer |
| `small` | about 0.5 GB | weak | faster than the meeting |

With an NVIDIA GPU, turbo runs many times faster than real time.

## Run locally

```bash
cd meeting-recorder
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # then paste your keys into .env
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
docker build -t icpac-minutes meeting-recorder
docker run -p 8000:8000 --env-file meeting-recorder/.env -v icpac-minutes-data:/home/user/app/data icpac-minutes
```

Put it behind HTTPS, which screen capture requires. Keep a single gunicorn worker, because jobs run in a background thread inside it, and give `/home/user/app/data` a persistent disk, or meetings vanish on restart.

**Sign-in.** `APP_PASSWORD` sets one team password. The Docker image sets `HOSTED=1`, so a hosted copy refuses to serve anything until `APP_PASSWORD` is set. `/health` stays open for the host's health check. On your own laptop, leave `APP_PASSWORD` empty and there is no sign-in. Changing the password signs everyone out. `SECRET_KEY` signs the cookie; if it is empty, one is made and kept in the data folder.

### Hugging Face Spaces (needs a PRO account)

`deploy_space.py` puts the app on a protected Space: the code stays private and the app opens at
`https://<you>-icpac-minutes.hf.space` for anyone with the team password. A private storage bucket is
mounted as the data folder to keep meetings across restarts and the 48-hour sleep; after the first
deploy, check that `/health` reports `"persistent": true` and that a meeting is still there after a restart. Run it on your own
computer, in this folder:

```bash
python -m venv .venv
.venv/bin/python -m pip install "huggingface_hub>=1.33,<2"
.venv/bin/hf auth login
.venv/bin/python deploy_space.py
```

On Windows use `.venv\Scripts\` in place of `.venv/bin/`. `hf auth login` asks for a token: make a classic
token of type *Write* at huggingface.co/settings/tokens. It stays on your computer. The script asks for the Groq
key, the Anthropic key and the team password (typing is hidden), saves them as Space secrets, and
uploads only the app's own files in one commit; it stops if it finds an API key written in the code.
Run it again to upload a new version, `--check` to see the build state and logs, and `--dry-run` to
list what would be uploaded. Open the app at its `hf.space` address rather than inside the Hugging
Face page, because sign-in and screen capture need the app in its own tab. `/health` shows
`"persistent": true` once the bucket is attached; without it the app shows a warning.

Host settings (secrets go in the host's secret settings, never in the repository): `GROQ_API_KEY`, `ANTHROPIC_API_KEY`, `APP_PASSWORD`, and optionally `SECRET_KEY`, `APP_NAME`, `CLAUDE_REPORT_MODEL`.

## Tests

```bash
pip install pytest
python -m pytest -q
```

The tests stub the OpenAI, OpenRouter and Anthropic calls and cover several cases: sign-in, the Claude request and its errors, chunk ordering and retries, ffmpeg splitting with timestamp offsets, the English/Kiswahili restriction, the prompt contents, reading uploaded `.pptx` and `.pdf` slides and adding them to the prompt, custom templates, report-only retries and error states.

## Privacy

Recordings, transcripts and reports are stored under `data/` on the server. The
configured transcription and report providers determine where inference happens.
Cloud providers receive the content needed for their stage. `TRANSCRIBER=local`
and `REPORT_PROVIDER=ollama` run inference on the application's own machine, with
no paid API fallback. Tell participants before recording and review generated drafts.

## Downloaded models and Hugging Face hosting

The hosted deployment is at https://huggingface.co/spaces/joe254h/icpac-rapporteur
and requires the owner's Hugging Face access. It runs both downloaded models
inside a private CPU Basic Docker Space. The model server is bound to loopback;
only the application port is exposed. See `Dockerfile.space`, `start-space.sh`
and `README.space.md`. CPU processing is slower than GPU inference. No paid
hardware or external inference credit is enabled by this configuration.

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

The hosted Space currently uses ephemeral storage. Download important recordings,
transcripts and reports before restarts or sleep. Persistent storage is a separate
deployment requirement; the laptop's existing meeting files are not migrated.
