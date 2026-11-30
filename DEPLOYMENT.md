# Deployment guide

## Architecture

Vercel serves the static browser interface. Audio uploads, API calls, media playback and downloads go directly from the browser to an HTTPS backend. The backend runs Flask, FFmpeg and one bounded job worker, uses a durable data directory, and calls the chosen transcription/report providers. There is no Vercel Function handling audio or background jobs.

Keep a single backend instance and `gunicorn --workers 1`. The process-local lock and filesystem store are not a distributed queue or database. For multiple backend instances, first migrate metadata/jobs to a database and durable queue, and audio to object storage with signed multipart uploads.

## 1. Configure the backend

Create backend environment variables using the hosting platform's secret settings. Generate `APP_ACCESS_TOKEN` with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Never put provider keys or the workspace token in Git, Vercel build variables or frontend source.

Lowest API-cost candidate to evaluate:

```dotenv
APP_ACCESS_TOKEN=<random value of at least 32 characters>
ALLOWED_ORIGINS=https://your-project.vercel.app
TRANSCRIBER=groq
GROQ_API_KEY=<backend secret>
GROQ_TRANSCRIBE_MODEL=whisper-large-v3-turbo
REPORT_PROVIDER=groq
GROQ_REPORT_MODEL=openai/gpt-oss-120b
REPORT_MAX_TOKENS=6000
GENERATE_AI_SLIDES=0
DATA_DIR=/your-durable-volume/meetings
HOSTED_EPHEMERAL=0
MAX_RECORDING_MINUTES=60
MAX_UPLOAD_MB=1024
MAX_SESSION_MB=1024
MAX_PENDING_JOBS=8
MAX_SESSIONS=200
MIN_FREE_DISK_MB=500
AUTO_RESUME_JOBS=1
```

For a Gemini comparison, change only the report-stage variables:

```dotenv
REPORT_PROVIDER=gemini
GEMINI_API_KEY=<backend secret>
GEMINI_MODEL=gemini-3.5-flash-lite
```

Direct Groq/Gemini deployments use the configured backend report model and ignore old OpenRouter selections saved in settings. Original transcript/audio stays available; there is no automatic cross-provider fallback. Set paid provider budgets and alert thresholds in their dashboards. `REPORT_MAX_TOKENS` caps output per call, not total monthly spend.

### Hugging Face backend

1. Back up important existing recordings and export transcript JSON before rebuilding the Space. Do not assume its current ephemeral files will survive.
2. Deploy the changed source using `Dockerfile.space` as the Space's `Dockerfile` and `README.space.md` as its `README.md` (keep this GitHub checkout's Vercel files separate).
3. Add backend secrets and provider variables above. `start-space.sh` starts only the web app for direct API providers, avoiding an unnecessary local LLM process.
4. Attach a durable volume and set `DATA_DIR` to its mounted path. Check that the mount supports append and atomic replacement; then restart and verify a test meeting survives. A bucket volume is not assumed to have every local filesystem guarantee.
5. For Vercel to call it directly, the web API must be reachable from visitors' browsers. The application requires the workspace token, even if the hosting URL is reachable. If the Space itself stays Hugging Face-private, use an authenticated server-side gateway and direct-to-object-storage uploads instead; this static frontend does not bypass the Hugging Face access gate. Never embed `HF_TOKEN` in the browser. Changing Space visibility is an operator decision, not part of building these files.
6. Use the actual direct application origin (normally an `https://…hf.space` URL), not the `huggingface.co/spaces/…` landing page, as `MEETING_API_BASE`.

The private ZeroGPU worker can remain private, with `HF_TOKEN` held only by the backend. Its source is a separate prerequisite; direct Groq/Gemini avoids that dependency. Free/sleeping hosting and shared GPU quotas are suitable for evaluation, not a guaranteed always-on service.

### Persistent container host alternative

Use the ordinary `Dockerfile` on a persistent Linux container host with HTTPS and a mounted data directory. This works with Render, a suitable VPS, or another long-running container service. On Render, choose a paid service with a persistent disk; keep one instance. The filesystem below `DATA_DIR` must survive restarts.

For a VPS, `compose.yaml` includes Caddy for HTTPS. Set `BACKEND_DOMAIN` to a domain whose DNS points to the VPS, open ports 80/443, configure `.env`, then run `docker compose up -d --build`. It keeps the application port internal and records meetings in a named volume. Protect and back up that volume. This file does not provision a VPS, DNS or backup service.

## 2. Deploy the interface to Vercel

1. Put these reviewed changes on a GitHub branch and import that branch into Vercel. Keep the project root at the repository root.
2. Select **Other** as the framework. `vercel.json` sets the install command, static build command, and `public` output directory. Do not select Flask/Python Functions.
3. Add only public build settings: `MEETING_API_BASE=https://your-backend-origin`, optional `APP_NAME`, and `MAX_RECORDING_MINUTES=60`. If storage is ephemeral, set `HOSTED_EPHEMERAL=1` so the interface warning remains visible. None of these variables is a credential.
4. Deploy a preview. Put its exact origin in the backend's `ALLOWED_ORIGINS` for testing. Do not allow wildcard origins or all Vercel preview domains. Add the final production domain after it is known and remove unused preview origins.
5. Open the site, enter the workspace access token, and verify provider readiness. The token stays in that browser tab's session storage and is sent in the Authorization header. Use HTTPS and sign out on shared devices. It authorizes the whole workspace; individual user accounts/ownership are a separate product feature.
6. Use browser network tools to verify uploads go directly to the backend. Downloads and audio use expiring, session-scoped links; those links grant read access to that meeting's media for up to one hour, so do not share them inadvertently.

Local static build: install `requirements.frontend.txt`, set `MEETING_API_BASE`, then run `python build_frontend.py`. Output includes only rendered HTML, explicitly copied static assets and the public backend URL.

## 3. Acceptance checks before relying on it

- An anonymous API request returns 401. A different website origin returns 403.
- Sign in, upload a short English clip, then a Kiswahili and a code-switched clip. Compare names, figures, decisions and action owners with a human reference.
- Try recording a meeting tab with microphone enabled and disabled. Confirm actual speech, not only an audio track, reaches the recording.
- Import a historical transcript and verify its meeting date. Upload historical audio with a supplied date; leave unknown dates unknown.
- Edit a report, download HTML/Word/transcript/slides and play stored audio. Confirm HTML cannot execute embedded script content.
- Drop the connection briefly and reconnect while recording. Pending chunks are still in browser memory; page reload/crash recovery of unuploaded chunks is not yet implemented.
- Restart during processing. A durable job record should resume and completed transcription chunks should be reused. Inference is at-least-once after crashes; a crash during a model call can incur a repeated charge.
- Test upload/session/queue/storage limits. A queue-full response leaves the meeting saved for manual retry.
- Restart/rebuild the backend and confirm the meeting remains. Restore a backup into an empty test directory and verify audio, report and metadata.

## 4. Backup and operations

Stop all web/job processes first, then run:

```bash
python backup_data.py backup --data-dir /your-data-dir --archive /secure-backups/meetings.tar.gz --server-stopped
python backup_data.py restore --data-dir /empty-restore-directory --archive /secure-backups/meetings.tar.gz --server-stopped
```

Backups contain private recordings, transcripts and reports. Store them encrypted with restricted access, outside the application volume, and test restoration regularly. Keep the operator's provider credentials separately; this script backs up only `DATA_DIR`. Resume the service after the snapshot. Use a new archive name for each backup.

Assign an operator for disk utilization, queue age/error rate, backups and monthly provider spend. Start with a written retention rule appropriate to your meetings; implement automatic deletion only after agreeing the rule and proving backups. The app does not currently schedule backups or enforce an organization-specific retention policy.

## Remaining scope

These changes address the review's concrete application faults and provide deployment configuration. Actual durable storage, external access controls, provider billing, domains, backup scheduling and hosted smoke tests must be configured in the chosen accounts. Multi-user ownership, a distributed queue, diarization, full browser-crash recording recovery and a separately audited GPU worker are not implemented by this patch.
