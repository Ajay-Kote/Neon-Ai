# NEON

NEON is a voice-first personal AI assistant for Windows with a typed terminal
mode. Ask questions in English, Hindi, or Roman Hinglish, or ask NEON to carry
out supported desktop actions. Chat uses a configured cloud provider. Windows
actions and their permission checks run locally.

**Current release:** v0.3.0 · 64 registered tools · 4 desktop workflows.
The maintainer reported 1,334 passing automated tests and 15/15 critical smoke
checks. Comprehensive manual Windows validation is still open.

## Features

- **Chat:** Gemini, Groq, and OpenRouter, with manual switching and opt-in fallback.
- **Voice:** Groq transcription, Edge or Windows SAPI speech, and optional local
  **Hey NEON** wake detection.
- **Windows control:** Find apps and files, manage windows, adjust audio and
  brightness, take local screenshots, and use supported keyboard, mouse, and
  clipboard operations.
- **Permissions:** Review protected actions in the terminal and explicitly
  approve or decline them before they run.

## Windows setup

From the repository root in PowerShell, use Python 3.12 and create an environment:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path -LiteralPath .env)) {
    Copy-Item -LiteralPath .env.example -Destination .env
}
```

For the default Gemini setup, fill in `GEMINI_API_KEY` and confirm the
`GEMINI_MODEL` in your local `.env`. Then start NEON:

```powershell
.\.venv\Scripts\python.exe main.py
```

Type `/status` to check the provider, `/help` for commands, or ask “What time
is it?” To set up other providers or configure microphone and speech consent,
follow the [user manual](docs/USER_MANUAL.md).

### Local Hey NEON wake word

The [voice guide](docs/USER_MANUAL.md#set-up-voice-and-hotkeys) covers
microphone setup and consent. For optional 16 kHz wake listening, install the
wake dependencies and download the three pinned ONNX assets into `data/wake`:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-wake.txt
New-Item -ItemType Directory -Force data/wake | Out-Null
$wakeModelSource = 'https://raw.githubusercontent.com/nfarina/neon/a63a945acc045ff12a340c2237606d7c2bc1ed84/wake/models'
foreach ($wakeModelFile in 'hey_neon.onnx', 'embedding_model.onnx', 'melspectrogram.onnx') {
    Invoke-WebRequest -Uri "$wakeModelSource/$wakeModelFile" -OutFile "data/wake/$wakeModelFile"
}
```

The model and feature extractors load locally. Use `/voice wake on` after
enabling recording and authorizing transcription.

## Development preview: local vision and controlled interaction

The Phase 4 preview adds typed `/vision` commands to observe an explicitly
approved display or foreground window without saving or uploading pixels.
`/vision inspect window` reads eligible accessibility labels and controls;
`/vision read window` reads visible text using optional local CPU OCR
(`python -m pip install -r requirements-vision.txt`). The reads never enter
the LLM and do not perform desktop actions. The separate Phase 4C
`/vision practice click` and `/vision practice type` commands preview one
approved effect in a disposable NEON-owned window and verify its result.
Phase 4D adds a single same-window read-only timeout recovery and a local
step report; no possibly delivered action is retried.
No general UI automation is enabled. See the
[Phase 4A observation guide](docs/PHASE_4A.md),
[Phase 4B grounding and OCR guide](docs/PHASE_4B.md),
[Phase 4C controlled interaction guide](docs/PHASE_4C.md),
[Phase 4D recovery guide](docs/PHASE_4D.md), and
[development tracker](docs/NEON_PROGRESS.md).

## Development preview: Gmail metadata-only communication

The Phase 5A preview introduces `/comm help`, `/comm connect gmail`,
`/comm status`, `/comm inbox`, `/comm disconnect` and `/comm revoke`.
Optional `requirements-communications.txt` supplies Google desktop OAuth.
An explicitly approved session verifies the exact account and reads up to
five sender/subject/date header sets only. No message body, attachment,
mailbox write or model-callable tool. Credentials are session-only; live
Google OAuth eligibility and qualification are not yet verified.
See [Phase 5A setup and security](docs/PHASE_5A.md).

The separate Phase 5B local practice preview provides `/comm practice draft`,
`preview`, `send`, `status`, `reconcile` and `discard` (with the
`/comm practice` prefix). Inspect an exact synthetic message and generated
sample attachment, explicitly confirm its unique operation, and simulate a
single fixture acceptance. No real recipients, network send, file upload or
new OAuth grant. See [Phase 5B practice and release gates](docs/PHASE_5B.md).

Phase 5C1 adds a separately authorized Google Calendar read-only preview
(`/comm calendar connect`, `/comm calendar upcoming`, and related
status/disconnect/revoke commands) and local Windows media status (`/comm media status`). The
Calendar read is limited to the primary owned calendar and one approved
seven-day page; the media status worker reads only the current source and
playback state, not audio or titles. See [Phase 5C1 setup and release gates](docs/PHASE_5C1.md).

Phase 5C2 adds `/comm calendar practice list`, `/comm calendar practice invite`,
`/comm calendar practice edit`, plus preview/apply/status/reconcile/discard.
Practise exact event and whole recurring-series changes with synthetic
guests, local/UTC preview, conflict detection and one-time confirmation.
No real invitation, calendar edit or sharing. See [Phase 5C2 practice and release gates](docs/PHASE_5C2.md).

Phase 6A adds typed `/web plan`, `/web confirm`, `/web sources`, and
`/web report`: anonymous read-only static HTTPS research with exact URL
approval, source timestamps and hashes, bounded local excerpts, and no
model access, scripts, forms, downloads or authenticated browser profile.
See [Phase 6A scope and release gates](docs/PHASE_6A.md).

Phase 6B adds `/web form inspect`, `/web form stage`, `/web form preview`,
and one-time `/web form apply` with exact synthetic destination/values,
revision binding, duplicate prevention and receipt-only reconciliation.
No real website submission or sensitive inputs. See [Phase 6B practice and
release gates](docs/PHASE_6B.md).

Phase 6C adds `/web download list`, `/web download stage`,
`/web download save`, and a separate `/web download open/read` approval.
Only synthetic text/CSV files, saved to a private temporary practice folder
without overwrite, then verified before inert-text display. No live
downloads or external app launch. See [Phase 6C scope and release gates](docs/PHASE_6C.md).

Phase 7A adds `/memory enable`, `/memory profile`, `/memory set`,
`/memory list` and exact approved `/memory delete`. Explicit local
preferences/project status/routine frequency, profile-specific plaintext
SQLite, no automatic ingestion or model access; consent off by default.
See [Phase 7A scope and release gates](docs/PHASE_7A.md).

## Documentation

| Document | What it covers |
| --- | --- |
| [User manual](docs/USER_MANUAL.md) | Installation, provider setup, voice and hotkeys, commands, all tools and workflows, permissions, and troubleshooting. |
| [Development roadmap](docs/DEVELOPMENT_ROADMAP.md) | Current architecture, release history, benchmark evidence, technical inventory, and future development phases. |
| [Practical testing checklist](docs/MANUAL_TEST_CASES.md) | Reconstructed Windows test cases for tools, workflows, permission decisions, voice, and failure scenarios. |
| [Documentation audit](docs/DOCUMENTATION_AUDIT.md) | Source evidence, configuration inventory, coverage gaps, and unverified findings. |
| [Documentation plan](docs/DOCUMENTATION_PLAN.md) | Documentation scope, priorities, and the coverage matrix. |

Historical README details and original line-number citations can be read
against the tagged version with `git show v0.3.0:README.md`.

## Contributing

Use the project virtual environment to run the offline checks:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m scripts.update_tool_inventory
git diff --check
```

The [tool inventory](tests/tool_inventory.json) records schemas, capabilities,
authorization metadata, and workflow dependencies. After an intentional
registration change, rerun the inventory command with `--write`, review the
snapshot diff, and run the [provider serializer tests](tests/test_intent_router.py).
Use [the roadmap’s benchmark notes](docs/DEVELOPMENT_ROADMAP.md#recorded-benchmark-evidence)
to find harnesses and distinguish offline results from live measurements.

### Local runtime files and retention

Keep `.env`, local runtime data, and exported diagnostics out of commits.
`data/` can hold the quota ledger, saved voice grants, and model assets.
`logs/` holds append-only provider and tool metadata with no automatic rotation.
Generated benchmark reports can go in the ignored `benchmarks/results/`.
Screenshots default to `Pictures/NEON Screenshots` in your Windows profile.
Review any custom output paths against [.gitignore](.gitignore).
