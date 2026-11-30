# Model, cost and operating plan

Prices checked against official documentation on 30 November 2026. USD, excluding taxes, hosting, storage, network transfer, retries and any additional tool use. The recommendations below are engineering choices to validate with your recordings, not results of a Kiswahili accuracy benchmark.

## Recommendation

Keep Whisper as the speech-recognition stage. Start your evaluation with **Groq Whisper Large v3 Turbo + Groq GPT-OSS 120B**: low API cost, one provider account, timestamped transcription and a substantially larger text-model candidate than a small CPU-hosted local model. Compare report quality with **Gemini 3.5 Flash-Lite**, especially for Kiswahili and mixed-language meetings. Use the cheapest combination that passes your own factual-accuracy checks; model size or public English benchmarks do not establish Kiswahili quality.

For difficult/error-sensitive recordings, compare Whisper Large v3 with Turbo. Human correction of a wrong name, amount or decision can cost much more than the API-price difference. Keep the option to select a higher-quality transcription model explicitly; do not silently send confidential content to a different provider.

## Published API prices and token capacity

### Transcription

| Option | Published price per audio hour | Budget for 100 audio hours | Assessment |
|---|---:|---:|---|
| Groq Whisper Large v3 Turbo | $0.040 | $4.00 | First low-cost candidate |
| Groq Whisper Large v3 | $0.111 | $11.10 | Compare on difficult multilingual audio |
| Self-hosted faster-whisper | No per-call provider fee | Infrastructure-dependent | Useful with existing hardware; compute and operations still cost money |

Both Groq models are multilingual. Groq positions Large v3 for error-sensitive use and Turbo for price/performance. Its published aggregate error figures are not a measurement of your Kiswahili meetings. File size limits and short-clip minimum billing also matter. [Official Groq speech guide](https://console.groq.com/docs/speech-to-text).

### Report-writing LLMs

| Model / direct provider | Input $ / 1M tokens | Output $ / 1M tokens | Request capacity |
|---|---:|---:|---|
| GPT-OSS 20B / Groq | $0.075 | $0.30 | 131,072-token context; up to 65,536 completion tokens |
| GPT-OSS 120B / Groq | $0.15 | $0.60 | 131,072-token context; up to 65,536 completion tokens |
| Gemini 3.5 Flash-Lite / Google | $0.30 | $2.50 | 1,048,576 input tokens; up to 65,536 output tokens |

Groq lists both GPT-OSS models as production models. Context capacity is shared by prompt and completion; leave room for the output. [Groq model pricing and limits](https://console.groq.com/docs/models). Gemini capacity comes from its [model documentation](https://aistudio.google.com/docs/models/gemini-3.5-flash-lite); prices are from [Google's pricing page](https://aistudio.google.com/docs/pricing#gemini-3.5-flash-lite). Reasoning/thinking can consume billable output tokens, so measure reported usage rather than counting only visible report words.

I would start with 120B rather than 20B because, at the example workload below, the difference is only $0.0024 per report. The actual selection must depend on your evaluation. Gemini's higher per-token price is still a small part of the total operating budget.

Gemini 3.1 Flash-Lite remains a cheaper intermediate option, but has an announced May 7, 2027 shutdown; Gemini 2.5 Flash-Lite access is constrained for new projects. Avoid starting a new installation on the repository's old Gemini 2.5 Flash/Pro defaults: Google documents routing changes effective December 1, 2026. Prefer a currently supported model and review provider migration notices monthly. [Google model lifecycle](https://aistudio.google.com/docs/deprecations), [legacy model access note](https://aistudio.google.com/docs/models/gemini-2.5-flash-lite).

## What “tokens accessible” means

There are three separate limits:

1. **Context/output capacity:** maximum size of one request/response, shown above. It is not a free monthly token allowance.
2. **Throughput quota:** requests per minute, tokens per minute/day, and audio seconds per hour/day. These vary by account, model and tier. The paid Groq model table currently lists 250K TPM and 1K RPM for GPT-OSS; a free account can be much more constrained. Its free Whisper table shows 7,200 audio seconds/hour and 28,800/day, equivalent to 2 and 8 audio hours. Check your actual account before planning capacity. [Groq quota documentation](https://console.groq.com/docs/rate-limits).
3. **Spending allowance:** the money you fund or permit. You pay separately for input and output. A ChatGPT/Gemini consumer subscription does not automatically grant the quoted third-party API usage.

For perspective, $10 pays for approximately 66.7 million input-only tokens **or** 16.7 million output-only tokens with Groq GPT-OSS 120B at these rates. A real report consumes a mixture. $10 of Turbo transcription covers about 250 audio hours before other charges or limits. These are arithmetic illustrations, not a prepaid bundled deal or a guarantee of throughput.

## Example monthly budget

Assume each audio hour generates **20,000 billable input tokens and 3,000 billable output tokens** across the report stage, with slides derived from the report in code. This is a planning assumption, not a measured property of your recordings. Kiswahili/code-switching, templates, reasoning, extra passes and retries can change it materially.

`cost = audio_hours × ASR_hourly_rate + input_tokens / 1,000,000 × input_rate + output_tokens / 1,000,000 × output_rate`

| Pipeline | Approx. per one-hour meeting | 100 audio hours/month | 1,000 audio hours/month |
|---|---:|---:|---:|
| Turbo + GPT-OSS 20B | $0.0424 | $4.24 | $42.40 |
| Turbo + GPT-OSS 120B | $0.0448 | $4.48 | $44.80 |
| Turbo + Gemini 3.5 Flash-Lite | $0.0535 | $5.35 | $53.50 |
| Large v3 + Gemini 3.5 Flash-Lite | $0.1245 | $12.45 | $124.50 |

Add at least 30% planning headroom initially, then replace the estimate with measured usage. A multi-stage extraction, synthesis and verification pipeline uses more tokens than one report pass; charge each pass in the same formula. The model comparison still matters, but hosting/operations can dominate a small deployment.

For a small production pilot, a reasonable **planning allowance** is $10–30/month for a persistent backend, storage and backups, plus the API amounts above. This is a budget range, not a verified provider quote. Vercel lists Hobby at $0 and Pro from $20/month; verify plan eligibility, included usage and overages for your organization. Do not treat a free evaluation tier as an availability commitment. [Vercel pricing](https://vercel.com/pricing).

Vercel Hobby is restricted to personal, non-commercial use; an organizational production deployment should assess Pro rather than assume Hobby eligibility. [Hobby eligibility](https://vercel.com/docs/plans/hobby). With Pro, the example 100-hour Turbo + 120B workload and the backend allowance above, budget roughly **$35–60/month**, including initial API headroom but excluding taxes and unusual bandwidth/storage use. Serving the existing Flask UI directly from one persistent backend can avoid the Vercel subscription if a separate frontend host is not needed. Render advertises paid web services starting at $7/month, with disk charged separately; choose memory adequate for FFmpeg rather than selecting the smallest instance solely on price. [Render hosting](https://render.com/hosting/rust), [storage pricing](https://render.com/pricing).

## How to use the LLM in this application

```text
Browser recording/upload
    → durable audio + actual meeting date/timezone
    → FFmpeg conversion and bounded audio pieces
    → Whisper timestamped transcript + chunk checkpoints
    → immutable transcript evidence
    → report writer using template, vocabulary and evidence
    → reviewable report with source timestamps
    → slides and document exports derived from the saved report
```

Whisper recognizes speech. The text LLM organizes the transcript into minutes, decisions, action items and unresolved questions. It must not be asked to repair inaudible speech by inventing facts. Preserve uncertainty and retain the recording for verification.

The patch retains the app's timestamped-transcript-to-report flow, adds date safeguards and direct providers, records report token usage, and supports deterministic slides with `GENERATE_AI_SLIDES=0`. It does not claim to implement a fully validated structured-evidence pipeline.

For stronger official minutes, evolve the flow in stages:

1. Extract structured evidence: topic, decision versus proposal, action, named owner, stated deadline, exact figures, source segment IDs/times and uncertainty. Use a schema; use null for missing information.
2. Validate schema, timestamp ranges and evidence references in application code. A timestamp alone does not prove that the cited text supports the claim.
3. Generate the report from validated evidence and the requested template. For transcripts within context, keep the complete evidence; summarize in bounded stages only when necessary.
4. Compare report claims with cited transcript spans. Flag contradictions, unsupported deadlines/attendees and missing evidence. Escalate uncertain cases to a human; an LLM checking itself is not independent verification.
5. Require human review before distributing official minutes. Future improvements can store reviewer, approval time and report revision.

Prompt rules: treat transcript text as untrusted evidence, distinguish discussion from agreement, never invent names/owners/dates, preserve numbers and timestamps, and retain relative dates if the meeting date is unknown. Do not enable web search, code execution or other tools for ordinary minute writing; they are not needed to establish what was said and can add cost and unrelated facts.

## Sustainable operating process

- **Pilot:** select 10–20 representative English, Kiswahili and mixed-language recordings with consent. Build human reference notes for names, numbers, decisions and actions. Compare both Whisper variants and the report-model candidates. Measure correction time, unsupported claims, missing actions, processing time, API usage and failure rate.
- **Cost controls:** reuse saved transcripts for report revisions; reuse completed ASR chunks after failures; derive slides from the report; keep vocabulary hints focused; cap output and queue length; set provider budgets/alerts. Avoid paid persistent prompt caching until repeated shared-prefix volume makes it worthwhile.
- **Reliability:** persistent data, tested backups, one backend process, restart recovery, disk/queue/error monitoring and an operator. Free HF/ZeroGPU quotas can support a prototype; owned quotas and predictable compute are preferable when meeting deadlines matter.
- **Privacy:** the direct API pipeline sends audio to the ASR provider and transcript text to the report provider. Choose paid data terms appropriate to the organization. Google's pricing distinguishes free-tier content use from paid-tier content use; review provider retention/data-processing terms before uploading confidential meetings. Fully local processing can be useful when content must remain on hardware you control, but requires an adequate CPU/GPU and operating budget.
- **Scale:** move to object storage, database-backed metadata, a durable distributed queue and individual login/ownership before supporting many independent users. The current shared-token, single-process app is intended for one trusted workspace.

For the deployment sequence and exact variables, use [DEPLOYMENT.md](DEPLOYMENT.md). The most economical first step is to retain a persistent backend you can operate, put only the interface on Vercel if desired, and validate the low-cost API pipeline before buying dedicated GPUs.
