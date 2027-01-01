# NEON master development roadmap and architecture

Baseline v0.3.0 · main · 6eee766728e63a017585e16746a5bd1a6d8ea053

For work after this historical baseline, see the
[development continuation and acceptance ledger](AUTONOMOUS_DEVELOPMENT.md).
It tracks implementation and qualification separately without rewriting the
original roadmap or release evidence.

## Contents

1. [Vision and status](#vision-and-status)
2. [Development history](#development-history)
3. [Current architecture](#current-architecture)
4. [Original ten-phase roadmap](#original-ten-phase-roadmap)
5. [Phase 3.1 performance and routing](#phase-31-performance-and-routing)
6. [Phase 3.2 architecture and scalability](#phase-32-architecture-and-scalability)
7. [Tool and workflow architecture](#tool-and-workflow-architecture)
8. [Security architecture](#security-architecture)
9. [Testing and release acceptance](#testing-and-release-acceptance)
10. [Target architecture](#target-architecture)
11. [Remaining implementation plan](#remaining-implementation-plan)
12. [Known issues and technical debt](#known-issues-and-technical-debt)
13. [Maintenance and evidence](#maintenance-and-evidence)

## Vision and status

NEON is a Jarvis-inspired personal assistant for Windows. The project aims to let a user ask questions and delegate bounded computer work in ordinary English, Hindi or Roman Hinglish. Voice is a primary interface. Text remains a full interaction surface and provides a trusted channel for protected approvals. Windows-first development gives the project a concrete set of OS contracts, devices and interactive-session constraints to validate. Platform portability is a possible extension once those contracts stabilize.

The hybrid design uses local components for device activity, Windows execution, optional intent inference, context selection and authorization. Cloud services currently handle conversational generation and transcription and can synthesize speech. SAPI can synthesize speech locally. The project aims to support open-source contribution through legible interfaces, reproducible fixtures and documented security ownership. Future integrations should preserve user control over data and side effects. An optional Android companion is a Phase 10 proposal for a tightly scoped companion to the Windows host.

| Baseline item | Evidence |
|---|---|
| Branch, commit and version | Local main and origin/main tracking ref at 6eee766728e63a017585e16746a5bd1a6d8ea053, tagged v0.3.0. Local refs verify Git history. Remote release artifacts and publication metadata remain unverified. |
| Runtime inventory | 64 registered tools and four workflows. Offline comparison of constructed registry with snapshot passed. |
| CLI and configuration | 43 syntax groups under the documentation audit's grouping convention, including two startup forms. 80 application environment names in Settings allowlist. |
| Validation | Maintainer reports 1,334 automated passes and 15/15 critical manual smoke checks. Case-level evidence for those smoke checks and comprehensive Windows acceptance are unavailable. |

Status terms in this roadmap identify different kinds of evidence. **Implemented** means current source contains the feature. **Tested** refers to a cited test or recorded test result, with its scope stated. **Maintainer-reported** identifies a result supplied with the release baseline. **Partial** means some planned scope or acceptance criteria remain open. **Experimental** applies to opt-in behavior still under evaluation. **Deferred** identifies backlog scope. **Planned** identifies a candidate for future approval.

| Phase | Status and implemented scope | Remaining work | Dependencies | Validation evidence | Release |
|---|---|---|---|---|---|
| 1 · AI Brain & Foundation | Implemented and released. Python terminal, cloud chat, context and tool contracts. | Original local conversational model deferred. | Python, configured route | Tag reports 113 passing tests historically. Current provider and agent test sources. | v0.1.0 |
| 2 · Voice Assistant | Implemented and released. Capture, Groq STT, Edge/SAPI, wake and continuous modes. | Broader devices, language, cancellation and recognition validation. | Phase 1, Windows audio, optional wake assets | Phase 2 README release evidence and voice suites. | v0.2.0 |
| 3 · Windows System Control | Released within defined safety scope. Native desktop tools and workflows. | Comprehensive manual coverage and original unsupported actions. | Phases 1–2, interactive Windows session | Inventory match and maintainer-reported baseline. | v0.3.0 |
| 3.1 · Routing and performance | Implemented instrumentation, quota and context work. Active intent selection experimental. | Live evaluation, cold-start cost and language coverage. | Optional pinned inference assets, Phase 3 contracts | Historical offline benchmarks and checked-in evaluation fixtures. | v0.3.0 |
| 3.2 · Architecture and scalability | Partial against full acceptance. Reduced pre-release scope shipped. | Full regression/live validation and residual coupling. | 3.1, policy and inventory parity | Source, tests and maintainer-reported smoke checks. | v0.3.0 |
| 3.3.1 · Documentation | Audit and documentation plan available. This roadmap records the engineering baseline. | Standalone manual and complete validation evidence. | Current source and inventory | Repository audit reports. | Post-tag documentation |
| 4 · Vision & Computer Use | Planned. Current local screenshot is a foundation. | Vision, UI grounding and verified interaction. | Phase 3 safety and qualification | Proposed gates below. | Unassigned |
| 5 · Communication & Applications | Planned. | Protected connectors and outbound actions. | Identity, authorization and optional Phase 4 adapter | Proposed gates below. | Unassigned |
| 6 · Browser & Internet Agent | Planned. | Isolated browse, research and protected submissions. | Untrusted-content boundary and action controls | Proposed gates below. | Unassigned |
| 7 · Personal Memory | Planned. Current conversational context is session-scoped. | Consent, persistence, retrieval and deletion. | Privacy and storage contracts | Proposed gates below. | Unassigned |
| 8 · Coding & Autonomous Agents | Planned. | Scoped editing, tests, Git controls and bounded delegation. | Shared executor, job budgets and workspace isolation | Proposed gates below. | Unassigned |
| 9 · Proactive Intelligence | Planned. | Scheduler, notifications and unattended policy. | Durable job state and emergency stop | Proposed gates below. | Unassigned |
| 10 · UI, Security & Deployment | Planned. | Desktop shell, packaging, release qualification and optional Android. | Approved release scope and security gates | Proposed gates below. | Unassigned |

## Development history

| Date | Source-backed milestone |
|---|---|
| 2026-11-27 | 2046832 introduced the recorded Phase 1 release and v0.1.0. The tag reports 113 passing tests. 9f209d4 records **Prompt 06**, voice foundation and capture. 9682044 added speech-to-text with Hinglish support. |
| 2026-11-29 | 373d84d released Phase 2 as v0.2.0. The retained feature/phase-2-voice branch points to this commit. |
| 2026-12-01 | Intermediate checkpoints precede Phase 3 integration. The dated 21.10.2 benchmark fixture records mocked provider and SQLite measurements. The historical audit describes a baseline of 373d84d plus a working tree, so it predates the tagged Phase 3 implementation. |
| 2026-12-02 | 939c574 delivered desktop control and agent orchestration. 8e1fff2 recorded offline registry, intent, context and system-prompt benchmarks. bdf93f3 recorded Phase 3 validation and exclusions. These commits correspond to the formerly proposed groups in the Phase 3 commit plan. |
| 2026-12-02 | 6eee766 fixed NEON-001 by aligning effective credential handling and filtering, with synthetic regressions. v0.3.0, main and feature/phase-3-desktop-control point to this commit in the checkout. |
| 2026-12-03 | Phase 3.3.1 documentation audit and plan established the 64-tool, four-workflow, 43-syntax-group and 80-variable documentation baseline. |

The evolution moved from a terminal agent and basic tools to voice capture and consent, then into domain-specific Windows services and a shared guarded executor. Later work reduced repeated schema assembly and bounded request/context costs while preserving local target evidence. Exact dates and transcripts for unrecorded implementation prompts are unavailable. [Historical commit plan](phase-3-commit-plan.txt) · [Documentation audit](DOCUMENTATION_AUDIT.md)

## Current architecture

| Repository area | Responsibilities and interface |
|---|---|
| main.py | CLI startup, settings, route wiring, registry, executor, terminal prompts and voice dispatch. |
| neon/core | NeonAgent coordinates turns, continuation and workflow state. agent_request prepares request models and declarations. agent_response handles results and user presentation. conversation_context retains and budgets completed turns. prompts supplies instruction material. config validates allowlisted environment fields and normalized credentials. |
| neon/intent | Local CPU encoder, example sets, scoring, confidence and capability selection. Explicitly installed pinned assets. |
| neon/llm | Common request/response, tool declarations, usage and error types. Gemini uses its SDK, Groq and OpenRouter use the chat-completions adapter. router controls route selection and recovery, quota persists attempt data and request_budget/voice_budget bound work. |
| neon/tools and neon/security | Built-in composition, cached registry definitions, validation and common execution, typed permission policy, monitoring and formatting of readings. |
| neon/desktop/applications and windows | Discovery across supported Windows sources, IDs and target identity, activation and window operations, native state observation, ambiguity handling. |
| neon/desktop/filesystem | Bounded metadata discovery, recent selections and guarded creation/copy/move/rename/recycle. Native path policies and workflow state constrain targets. |
| neon/desktop/input and output | Foreground-aware input and typed clipboard read, endpoint audio, display brightness and native verification. |
| Other desktop modules | Screenshot capture to local files, power and fixed diagnostics, capability probing and common Windows platform/COM adapters. |
| neon/voice | SoundDevice microphone, WebRTC VAD, optional openWakeWord, Groq transcription, normalization, language selection, Edge/SAPI synthesis, playback, trust, barge-in and timing. |
| neon/utils and data interfaces | Provider audit and timing, local quota database, local voice trust, local screenshot output and JSONL audit metadata. No long-term personal memory implementation is evidenced in neon/memory. |
| tests, scripts and benchmarks | Pytest fixtures and provider/device doubles, parity snapshot, opt-in diagnostic scripts, benchmark harnesses and frozen evaluation datasets. |

Application data moves as typed request and response models, Pydantic tool arguments and structured tool results. User text and selected history can reach a chat provider. Local selection, permission and final handler execution stay on the host. A provider request can expose descriptions and schemas, while authorization stays with the executor and current trusted request evidence. Local verification may distinguish a submitted dispatch, observed Windows state and unverified outcome. [Entry point](../main.py) · [Agent](../neon/core/agent.py) · [Requests](../neon/core/agent_request.py) · [Responses](../neon/core/agent_response.py)

### 1. Overall current architecture

```mermaid
flowchart LR
    CLI["Terminal and settings"] --> Agent["NeonAgent"]
    Voice["VoiceCommands"] --> Agent
    Agent --> Context["Context and workflow state"]
    Agent --> Intent["Optional local intent router"]
    Agent --> Registry["Tool registry"]
    Agent --> Router["RoutedProvider"]
    Router --> Providers["Gemini / Groq / OpenRouter"]
    Router --> Quota["SQLite quota and provider audit"]
    Agent --> Executor["ToolExecutor"]
    Executor --> Policy["PermissionPolicy and target checks"]
    Executor --> Desktop["Windows domain adapters"]
    Executor --> Audit["Tool audit metadata"]
```

### 2. Typed request lifecycle

```mermaid
flowchart TD
    T["Terminal input"] --> C{"Slash command?"}
    C -->|Yes| CLI["Local command dispatcher"]
    C -->|No| P["Prepare turn, select history and eligible declarations"]
    P --> R["Provider response or eligible local handling"]
    R --> A["Validate response and resolve requested action"]
    A -->|Eligible action| E["Workflow or guarded tool execution"]
    E -->|Structured result| A
    A -->|Final reply| O["Render response and update session context"]
```

### 3. Voice request lifecycle

```mermaid
flowchart LR
    A["Start / F8 / optional local wake"] --> B["Bounded PCM capture or VAD"]
    B --> C{"Groq STT authorized?"}
    C -->|Yes| D["Transcribe and normalize"]
    C -->|No| X["Show consent or setup guidance"]
    D --> E["Voice turn through NeonAgent"]
    E --> F["Text and optional Edge or SAPI speech"]
    F --> G["Eligible follow-up, then standby"]
    H["F9 mute / Esc / manual interruption"] --> I["Cancel or stop active voice work"]
```

Wake recognition detects the phrase, not a speaker identity. F8 requests capture, F9 toggles mute in voice mode and Esc cancels capture/work or playback and clears pending clarification where supported. Follow-up listening and typed approval are separate states. Protected spoken requests can return a typed-confirmation requirement. Tool-free voice streaming suppresses tool access for that turn. Groq STT language modes are auto, en, hi and hinglish. Auto relies on provider behavior. Hinglish adds local Devanagari normalization for Roman output. Reply language and voice selection use explicit preferences and turn context. [Voice CLI](../neon/voice/cli.py) · [Audio](../neon/voice/audio.py) · [VAD](../neon/voice/vad.py) · [Wake](../neon/voice/wake.py) · [STT](../neon/voice/stt/groq.py) · [TTS service](../neon/voice/tts/service.py)

### 4. Intent routing and tool selection

```mermaid
flowchart TD
    A["Current request and eligible context"] --> B{"Routing mode"}
    B -->|Off| F["Baseline eligible declarations"]
    B -->|Observe| O["Score and observe proposal"]
    O --> F
    B -->|Active| S["Score and apply safety and confidence gates"]
    S -->|Uncertain or unavailable| F
    S -->|Confident and eligible| G["Select capability groups and dependencies"]
    F --> P["Provider declarations"]
    G --> P
    P --> E["Independent executor authorization"]
```

### 5. Provider fallback and quota recovery

```mermaid
flowchart TD
    A["Route selection and request budget"] --> B{"Candidate eligible and capacity available?"}
    B -->|Yes| C["Generate and account for attempt"]
    B -->|No| D["Consider next configured eligible route"]
    C -->|Success| S["Return response or continue on bound route"]
    C -->|Retryable| R{"Retry allowed within deadline?"}
    R -->|Yes| B
    R -->|No| D
    D -->|Fallback enabled and candidate exists| B
    D -->|Unavailable| X["Return provider error / retry guidance"]
    S --> N["Reassess primary eligibility on subsequent turns"]
```

Quota-aware routes use account and model profiles, persistent minute/day accounting, token estimates, provider-reported usage where available, continuation reservation and cooldowns. Request budgets cover connection, attempts, retries and a turn deadline. Voice uses a tighter budget. Model and provider fallback are separately controlled. Eligibility depends on route setup and verified account profiles, with additional handling for legacy/default configuration. Continuations and already-streamed output constrain retries and switching. Local accounting estimates capacity based on observed usage and does not know every client using the account. [Provider interface](../neon/llm/base.py) · [Router](../neon/llm/router.py) · [Quota](../neon/llm/quota.py) · [Request budgets](../neon/llm/request_budget.py) · [Token accounting](../neon/llm/token_usage.py)

### 6. Tool authorization and execution

```mermaid
flowchart TD
    A["Registered tool call"] --> V["Lookup, enablement and schema validation"]
    V --> E["Check actual request evidence and bind target"]
    E --> P{"Effective permission"}
    P -->|Blocked or invalid| R["Reject and report"]
    P -->|Protected typed turn| T{"Approve in terminal?"}
    P -->|Protected voice turn| Y["Return typed-confirmation requirement"]
    T -->|Declined or expired| R
    T -->|Approved| D["Recheck cancellation, availability and replay"]
    P -->|Allowed| D
    D --> H["Invoke handler and observe result"]
    H --> O["Structured outcome and audit metadata"]
```

### 7. Workflow orchestration

```mermaid
flowchart TD
    A["Virtual workflow request"] --> B["Validate workflow schema and contextual evidence"]
    B --> C{"Target selection resolved?"}
    C -->|No| Q["Clarify or report missing target"]
    C -->|Yes| S["Build bounded sequence or mapped action"]
    S --> E["Send next registered action through executor"]
    E -->|More eligible steps| E
    E -->|Complete or interrupted| R["Report completed, failed and skipped actions"]
```

Application discovery can precede a window action, including reordering a matching launch in a desktop plan. A failed launch can suppress dependent window actions. File mutation failure can stop remaining operations. Already completed actions remain visible. The recent-context restoration workflow covers supported window/volume/brightness operations. [Workflow source](../neon/core/agent.py) · [Desktop intent contracts](../neon/desktop/intents.py) · [Permission levels](../neon/security/permissions.py) · [Executor](../neon/tools/execution.py)

## Original ten-phase roadmap

The estimates below are original prototype estimates. Current delivery dates and release versions are unassigned. See the [remaining implementation plan](#remaining-implementation-plan) for gated proposals.

| Phase and original estimate | Original objectives and candidate technologies | Expected outcome |
|---|---|---|
| 1 · AI Brain & Foundation · 2–3 hours | Compare prior repositories, set up Python, integrate local and cloud LLMs, dynamic tools, permission checks, logs and context. Python, Gemini API, Ollama, Pydantic. | Understand instructions, reason and select appropriate tools. |
| 2 · Voice Assistant · 3–5 hours | Hey NEON, STT/TTS, English/Hindi/Hinglish, continuous and interruptible speech, background listening and mute. OpenWakeWord, Faster Whisper, Silero VAD, Edge TTS, Piper. | Natural hands-free conversation. |
| 3 · Windows System Control · 3–5 hours | App open/close/switch, audio/display, files, keyboard/mouse, approved terminal commands, CPU/GPU/RAM/battery, screenshots and clipboard. PyAutoGUI, pywinauto, psutil, PowerShell, Windows APIs. | Control the laptop through voice and text. |
| 4 · Vision & Computer Use · 1–3 days | Capture and understand screens, locate controls, read errors, navigate new apps, perform and verify multi-step tasks. MSS, vision LLMs, Windows UI Automation, PyAutoGUI. | Understand the screen and interact intelligently. |
| 5 · Communication & Applications · 1–2 days | WhatsApp messages and files, Gmail, Calendar and meetings, Spotify, YouTube and Telegram. Playwright, official APIs, desktop automation. | Perform authorized communication and app tasks. |
| 6 · Browser & Internet Agent · 1–2 days | Search, research, navigate, fill forms, download, compare products, discover internships, extract and summarize. Browser Use, Playwright, MCP. | Perform multi-step browser tasks. |
| 7 · Personal Memory · 1–2 days | Remember conversations, preferences, projects, documents/PDFs and routines, with editing and deletion. SQLite, Mem0, ChromaDB, RAG. | Personalize assistance under user control. |
| 8 · Coding & Autonomous Agents · 2–3 days | VS Code interaction, project changes, debugging/testing, Git/GitHub, Codex CLI and specialized delegation. MCP, Git, Codex CLI, agent orchestration. | Act as a software development assistant. |
| 9 · Proactive Intelligence · 1–2 days | Scheduled jobs, briefings, internship discovery, temperature alerts, meetings/deadlines, background work and notifications. APScheduler, Windows Task Scheduler, psutil. | Perform approved tasks without a voice prompt. |
| 10 · UI, Security & Deployment · 2–4 days | Jarvis-style desktop UI, waveform, tray, startup, history, hardening, emergency stop, speed, installer and optional Android. React, Tauri, FastAPI, WebSockets. | Distribute a usable Windows assistant. |

### What Phases 1–3 delivered

**Phase 1.** Python and Pydantic support typed settings, conversation and dynamic tool declarations. Gemini is the initial conversational path, and current source also supports Groq and OpenRouter. The shell is Rich/prompt-toolkit, with provider abstraction, structured errors and local tool permission and audit policy. The repository comparison history is incomplete and Ollama/local conversational generation was deferred. Historical v0.1.0 testing is documented by the tag. Current agent and provider tests verify further behavior with fixtures. [Agent tests](../tests/test_agent.py) · [Provider tests](../tests/test_chat_providers.py)

**Phase 2.** SoundDevice capture and WebRTC VAD replaced the original tentative Silero approach. Cloud Groq Whisper is the implemented recognizer. Faster Whisper and offline STT are deferred. Edge streaming is the online output route and installed Windows SAPI is the local option with optional fallback. Piper was a candidate. Optional openWakeWord uses pinned local ONNX assets and 16 kHz capture. Manual barge-in, F8/F9/Esc, follow-up windows, opt-in trust, language normalization and tool-free streamed answers are implemented. Device access, wake accuracy, accent coverage and repeated cancellation under real playback require qualification. [Release evidence](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L1333) · [Voice mode tests](../tests/test_voice_mode.py) · [Voice wake tests](../tests/test_voice_wake.py)

**Phase 3.** The delivered families are application discovery/activation, running application and window enumeration, window focus/state/close, volume and mute, brightness, bounded local filesystem discovery and mutations, limited foreground keyboard and pointer operations, clipboard, screenshots, system observation, power and fixed terminal diagnostics. Implementation relies on Windows APIs/native adapters and psutil. There is no general shell execution. Input is constrained to supported Notepad/Calculator interactions and explicit clipboard policies. GPU/CPU temperature reporting depends on locally available sensors and is narrower than full GPU telemetry. Arbitrary targets, unsupported/elevated windows and display types, and unrestricted control of new applications remain outside shipped scope. See the full inventory below. [Registration](../neon/tools/builtin.py) · [Desktop capability probe](../neon/desktop/capabilities.py) · [Power and terminal tests](../tests/test_power_terminal.py)

## Phase 3.1 performance and routing

The archived sequence is incomplete. **21.5** is identified by the benchmark's legacy scorer and independent set. **21.5.1** is identified by the separately frozen independent dataset. **21.9** labels the offline end-to-end harness. **21.10** labels the documented voice timeout trace. **21.10.2** is explicitly named in the provider-manager fixture. Source exists for intermediate prompt, context and provider work. Assignments to **21.6**, **21.7**, **21.8**, **21.10.1** or further prompt numbers are unverified. [Benchmark CLI](../scripts/benchmark_intent_router.py) · [21.5.1 dataset](../benchmarks/intent_21_5_1_independent.json) · [21.9 report](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L1681) · [21.10 trace](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L1331) · [21.10.2 fixture](../benchmarks/provider-manager-21.10.2.json)

| Problem | Current implementation and validation | Remaining work |
|---|---|---|
| Full tool exposure on broad inputs | Optional quantized multilingual MiniLM ONNX, pinned tokenizer, exemplar cosine scores, regularized NumPy supervised classifier and balanced action/conversation head. Hybrid blends exemplar and learned scores and incorporates bounded context and spoken/multilingual examples. Calibration uses action, margin, contextual and action-evidence thresholds with overrides. Weak evidence, conflicts or unavailable assets preserve baseline tools. Observe scores without changing exposure, and active is experimental. Capability dependencies preserve required supporting tools. [Router](../neon/intent/router.py) · [Assets](../neon/intent/assets.py) · [Spoken examples](../neon/intent/spoken_examples.py) · [Selection](../neon/intent/selection.py) · [Tests](../tests/test_intent_router.py) | Freeze and evaluate additional realistic spoken/short Hinglish cases, measure prewarm or cached fitting, and gate active adoption on outcome and payload evidence. |
| Large instructions and repeated declarations | Instructions vary with relevant task and eligible declarations. Published schemas are cached in the registry, deep-copied on return, and serialized into provider wire formats. Tool-free streaming omits tool payload. [Prompt](../neon/core/prompts.py) · [Prompt benchmark](../scripts/benchmark_system_prompt.py) · [Registry benchmark](../scripts/benchmark_tool_registry.py) · [Registry cache tests](../tests/test_tool_registry_cache.py) | Compare equivalent requests before and after any future change. Preserve safety instructions for offered tools and measure serialization independently. |
| Conversation history growth | Retain up to 12 completed turns by default, prefer three recent turns, and apply a soft 3,072-byte history budget. Explicit preferences and relevant older turns can survive selection. Preserve current request/current call–result pairing and local target context. Compact known results without cloud summarization. [Context](../neon/core/conversation_context.py) · [Payloads](../neon/llm/tool_payloads.py) · [Test](../tests/test_conversation_context.py) | Validate long multilingual exchanges, sensitive result handling and semantic loss. |
| Usage and latency attribution | Track provider attempts, retries, continuations, observed token fields and timings, distinguishing missing/synthetic metrics. Provider logs support local usage reporting. Voice timing separates capture, STT, model, synthesis and playback. [Token accounting](../neon/llm/token_usage.py) · [Usage report](../scripts/provider_usage_report.py) · [Performance benchmark](../scripts/benchmark_live_performance.py) · [Tests](../tests/test_performance_accounting.py) | Collect controlled measured latency and real provider usage only under an approved live test procedure. |
| Rate limits, unavailable primaries and budget overruns | SQLite quota ledger, RPM/TPM/day limits and reserve/reconcile flow. Configured routes can use Gemini→Groq or OpenRouter according to effective fallback order, eligibility, quota and cooldown. Primary recovery reassesses readiness. Voice deadlines account for STT/spoken session needs through bounded AI attempts and retries. Continuation safety restrains mid-task rerouting. [Router](../neon/llm/router.py) · [Quota](../neon/llm/quota.py) · [Quota tests](../tests/test_quota_manager.py) · [Recovery tests](../tests/test_provider_recovery.py) | Validate real-account behavior and reservation recovery edge cases. Default fallback remains off. |
| Slow time to first audio and speech cancellation | Edge streaming, incremental tool-free replies, playback prebuffer, separate TTS timing and interruption. Localized short replies and offline fallback depend on mode and endpoint eligibility. [Voice benchmark](../scripts/benchmark_voice_bottlenecks.py) · [Streaming](../neon/voice/tts/streaming.py) · [Voice tests](../tests/test_voice_barge.py) | Measure real devices, repeated interruption and long-run resource use. |

### Recorded benchmark evidence

| Historical evidence | Result and limits |
|---|---|
| Intent standard, independent, safety and fresh | 99/78/45/34 cases. Historical audit reports candidate wire size 40,687→32,132, 40,699→34,284, 40,706→36,388 and 40,698→33,743 bytes. Full-tool fallback was 65.7%, 75.6%, 80.0% and 73.5%. Hinglish top-group accuracy was 67.7%, 62.5%, 38.5% and 46.2% respectively. Historical fixture had 52 tools plus three workflows. Effective recall includes fallback and these candidate payloads do not measure actual observe-mode savings. |
| Historical cold MiniLM measurement | 8,638 ms first-route wall, 422.04 MiB RSS increase, around 17–20 ms warm medians across the holdouts. Separate README 21.9 run recorded 3.06 seconds for its first case, a different harness. No comparable repeated cold-start improvement is established. |
| System prompt and context | Historical mocked executor fixture used 55 declarations and 6,247 instruction bytes, versus 1,150 without an executor. This is a scope comparison. Same synthetic long-history request in README fell 53,397→43,659 bytes with a context budget. No matched live token comparison. |
| Prompt 21.9 | 16 synthetic turns, 18 mocked Gemini generations, two continuations, zero reported failures. Warm turn median/p95 31.51/51.20 ms. Schema construction 13.86/14.51 ms. Token counters were fixtures. |
| Prompt 21.10 / 21.10.2 | README records two prior voice reads limited to five seconds apiece and a revised first-attempt cap of ten seconds under the same default 18-second AI budget. The mocked fixture records 1.148 ms legacy router success median, 0.0054 ms quota estimate per call and 8.9329 ms SQLite charge/reconcile per call. The fixture is a component baseline, without a paired speedup result. |
| Provider recovery and voice bottlenecks | Historical audit reports offline selection stress passed 18 scenarios, with synthetic usage. Simulated warm first PCM was 631.79→349.99 ms across old/current playback configurations, zero fixture underruns in both. Real audio, network and full provider cost remain unverified. |

[Calibration data](../benchmarks/intent_safety_calibration.json) · [Safety holdout](../benchmarks/intent_safety_holdout.json) · [Context benchmark](../scripts/benchmark_conversation_context.py) · [Provider recovery benchmark](../scripts/benchmark_provider_recovery.py)

## Phase 3.2 architecture and scalability

The released architecture work met a reduced acceptance scope. The original eight workstreams retain separate acceptance gates.

| Subphase | Purpose, implementation and evidence | Remaining work and acceptance |
|---|---|---|
| 3.2.1 · Architecture and tool inventory audit | Historical audit mapped modules, capabilities and issues. Current source-built inventory matches the snapshot. [Snapshot](../tests/tool_inventory.json) | Reconcile historical issue claims against the tag and update affected ledger entries after future registry changes. Accept when all registered tools and workflows trace to source and policy. |
| 3.2.2 · Permission contract hardening | Static BLOCKED is rejected before authorization, guarded actions require evidence and a valid callback, and invalid outcomes deny execution. Typed approval and voice deferral are exercised by mocked contracts. NEON-001 is fixed at v0.3.0. [Permissions](../neon/security/permissions.py) · [Contracts](../tests/test_permission_contract.py) | Qualify native target drift and protected actions with controlled fixtures. Accept when blocked, cancelled, stale and replayed requests cause no new side effect and redacted evidence demonstrates the path. |
| 3.2.3 · Registry caching and capability validation | Registry caches schemas, invalidates the visible snapshot on registration or enablement changes, and deep-copies exposed declarations. Provider-visible tools require valid capability mappings. [Registry](../neon/tools/registry.py) · [Cache tests](../tests/test_tool_registry_cache.py) | Measure copy and serialization costs at increased inventory sizes before changing the cache. Accept contract parity and mutation isolation with comparable benchmarks. |
| 3.2.4 · Inventory parity and testing guardrails | Snapshot compares schemas, capabilities, order, flags, policy callback identities and workflow dependencies. Shared mocked dispatch tests cover all rows. [Comparator](../scripts/update_tool_inventory.py) · [Tests](../tests/test_permission_contract.py) | Add a reproducible Windows CI lane and review expected snapshot diffs. Accept a clean run plus explained intentional changes. |
| 3.2.5 · Desktop folder restructuring | Applications, filesystem, input, output and windows are domain packages with adapters and services. Test support groups desktop fixtures. [Desktop tree](../neon/desktop/) · [Fixtures](../tests/support/) | Maintain ownership and import boundaries as new domains land. Accept unchanged behavior through normal entry points and domain tests. |
| 3.2.6 · Agent orchestration refactoring | Request, response and context have distinct modules. Agent still owns large provider/plan loops and contextual state. [Agent](../neon/core/agent.py) · [Request](../neon/core/agent_request.py) · [Response](../neon/core/agent_response.py) | Partial. Characterize traces before extracting bounded orchestration, as in NEON-010. Accept parity of order, target, cancellation, tool continuation and partial-result reporting. |
| 3.2.7 · Logs, benchmarks and Git cleanup | Metadata audits, tracked datasets and benchmark scripts, plus local artifact exclusions. Phase 3 commit groups have corresponding Git milestones. [Ignores](../.gitignore) · [Benchmarks](../benchmarks/) · [Commit plan](phase-3-commit-plan.txt) | Verify local retention and access isolation without reading private logs. Accept redacted reproducible fixtures and reviewed artifact exclusions. |
| 3.2.8 · Final regression and live validation | Maintainer reports 1,334 automated passes and 15/15 smoke checks. The current inventory was rechecked offline for this document. | Partial. Recover detailed checklist, qualify representative physical Windows and supported provider/device scenarios, and record platform and case-level evidence. |

## Tool and workflow architecture

A registered tool binds a name, Pydantic schema, capability mapping, handler and authorization policy. Provider-visible declarations describe enabled and eligible tools, exclude static BLOCKED tools and can include virtual workflow schemas. Workflow names are reserved. A virtual workflow is recognized by the agent and delegates to underlying registered actions. Services, validators and local shortcuts are implementation helpers and do not increase the registry count.

| Virtual workflow | Responsibility and authorization | Evidence |
|---|---|---|
| open_application | Discovers a uniquely identified app and launches it through application tools. Both lookup and launch must be available. Ambiguity produces clarification and the launcher establishes effective permission. | [Agent](../neon/core/agent.py#L951) · [Application tests](../tests/test_application_tools.py) |
| manage_window | Uses discovery and supported window operations to resolve focus, minimize, maximize, restore, close or show desktop. A unique eligible target and respective tool permission apply. | [Agent](../neon/core/agent.py#L892) · [Window tests](../tests/test_window_tools.py) |
| desktop_plan | Accepts one to four supported, evidence-bound actions. Underlying capability and per-step policy matter. Reports partial outcomes and skips affected operations on supported failure paths. | [Agent](../neon/core/agent.py#L1021) · [Intent contracts](../neon/desktop/intents.py) · [Orchestration tests](../tests/test_agent_orchestration.py) |
| restore_previous | Maps one verified recent context to restore_window, set_brightness or set_volume. Missing or competing context prevents a speculative restore. | [Agent](../neon/core/agent.py#L378) · [Output tests](../tests/test_output_controls.py) · [Orchestration tests](../tests/test_agent_orchestration.py) |

### Registered tools

The table lists registry categories, including the broad desktop category, alongside the narrower capability mappings. “Guard” means the tool requires application-level request evidence and a dynamic authorization callback. Dynamic policy can block a call even if its declared level permits execution. A protected spoken request must use the typed path. The shared mocked dispatch suite parametrizes every registration. Domain links point to relevant evidence whose exact assertions and fixture scope vary. [Registry snapshot](../tests/tool_inventory.json) · [Shared dispatch tests](../tests/test_permission_contract.py#L261)

| Name | Category | Responsibility | Implementation | Capabilities | Declared permission | Runtime authorization | Confirmation | Related tests |
|---|---|---|---|---|---|---|---|---|
| get_local_time | system | Get the current date and time from the host Windows clock. | [builtin.py](../neon/tools/builtin.py#L60) | system | read_only | Static policy | None in eligible normal path | [system_tools](../tests/test_system_tools.py#L79) · [localized_voice_readings](../tests/test_localized_voice_readings.py#L55) |
| get_battery_status | system | Read the host battery percentage, active charging, and AC connection status. Null readings indicate unavailable information. | [builtin.py](../neon/tools/builtin.py#L67) | system | read_only | Static policy | None in eligible normal path | [system_tools](../tests/test_system_tools.py#L48) · [chat_providers](../tests/test_chat_providers.py#L153) |
| get_memory_usage | system | Read total, used, and available physical RAM in bytes and RAM usage percentage. | [builtin.py](../neon/tools/builtin.py#L86) | system | read_only | Static policy | None in eligible normal path | [system_tools](../tests/test_system_tools.py#L56) · [chat_providers](../tests/test_chat_providers.py#L153) |
| get_cpu_usage | system | Read system-wide CPU utilization, logical and physical core counts, and processor architecture. | [builtin.py](../neon/tools/builtin.py#L99) | system | read_only | Static policy | None in eligible normal path | [system_tools](../tests/test_system_tools.py#L65) · [localized_voice_readings](../tests/test_localized_voice_readings.py#L55) |
| get_disk_usage | system | Read total, used, and free bytes by local Windows drive letter. | [monitoring.py](../neon/tools/monitoring.py#L42) | system | read_only | Static policy | None in eligible normal path | [monitoring](../tests/test_monitoring.py#L25) |
| get_system_uptime | system | Read elapsed seconds since the local operating system booted. | [monitoring.py](../neon/tools/monitoring.py#L70) | system | read_only | Static policy | None in eligible normal path | [monitoring](../tests/test_monitoring.py#L44) |
| list_process_usage | system | Rank sampled running processes by resident memory or recent CPU usage. Results may be partial. | [monitoring.py](../neon/tools/monitoring.py#L83) | system | read_only | Static policy | None in eligible normal path | [monitoring](../tests/test_monitoring.py#L60) |
| get_network_status | system | Read local interface link status, reported speed, and cumulative traffic. Internet reachability is not tested. | [monitoring.py](../neon/tools/monitoring.py#L137) | system | read_only | Static policy | None in eligible normal path | [monitoring](../tests/test_monitoring.py#L96) |
| get_hardware_temperatures | system | Read the highest available CPU or GPU sensor temperature in Celsius. Unsupported sensors are reported. | [monitoring.py](../neon/tools/monitoring.py#L178) | system | read_only | Static policy | None in eligible normal path | [monitoring](../tests/test_monitoring.py#L113) |
| lock_workstation | power | Request locking the current Windows workstation. | [power.py](../neon/desktop/power.py#L181) | system | low_risk | Guard · lock_permission | None in eligible normal path | [power_terminal](../tests/test_power_terminal.py#L120) |
| request_power_action | power | Request sleep, hibernate, shutdown, restart or sign-out with typed confirmation. | [power.py](../neon/desktop/power.py#L186) | system | confirm | Guard · action_permission | Typed | [power_terminal](../tests/test_power_terminal.py#L50) |
| list_power_plans | system | List the available Windows power plans. | [power.py](../neon/desktop/power.py#L207) | system | read_only | Static policy | None in eligible normal path | [power_terminal](../tests/test_power_terminal.py#L188) |
| get_active_power_plan | system | Read the active Windows power plan. | [power.py](../neon/desktop/power.py#L211) | system | read_only | Static policy | None in eligible normal path | [power_terminal](../tests/test_power_terminal.py#L188) |
| set_power_plan | power | Set and verify an available Windows power plan after typed confirmation. | [power.py](../neon/desktop/power.py#L251) | system | confirm | Guard · plan_permission | Typed | [power_terminal](../tests/test_power_terminal.py#L167) |
| run_terminal_diagnostic | system | Run the fixed read-only Windows version diagnostic. | [terminal.py](../neon/desktop/terminal.py#L139) | system | read_only | Guard · diagnostic_permission | None in eligible normal path | [power_terminal](../tests/test_power_terminal.py) (domain) |
| list_installed_apps | desktop | List a small sample of installed Windows apps only when the user asks for a list. | [catalog.py](../neon/desktop/applications/catalog.py#L177) | applications | read_only | Static policy | None in eligible normal path | [application_tools](../tests/test_application_tools.py#L50) · [system_tools](../tests/test_system_tools.py#L79) |
| find_application | desktop | Find a Windows app by name before launching it. Ask the user to choose if ambiguous. | [catalog.py](../neon/desktop/applications/catalog.py#L182) | applications | read_only | Static policy | None in eligible normal path | [application_tools](../tests/test_application_tools.py#L50) · [system_tools](../tests/test_system_tools.py#L79) |
| launch_application | desktop | Open one Windows app by discovery ID on an explicit user request. Some apps require typed confirmation. | [catalog.py](../neon/desktop/applications/catalog.py#L290) | applications | confirm | Guard · ApplicationCatalog.request_permission | Typed unless the low-risk exception applies | [application_tools](../tests/test_application_tools.py#L72) · [chat_providers](../tests/test_chat_providers.py#L153) |
| list_running_apps | desktop | List running user-facing apps and their visible window counts. | [service.py](../neon/desktop/windows/service.py#L244) | windows | read_only | Static policy | None in eligible normal path | [window_tools](../tests/test_window_tools.py#L32) · [system_tools](../tests/test_system_tools.py#L79) |
| list_open_windows | desktop | List window IDs and states, optionally by exact app name or catalog ID. | [service.py](../neon/desktop/windows/service.py#L219) | windows | read_only | Static policy | None in eligible normal path | [window_tools](../tests/test_window_tools.py#L32) · [system_tools](../tests/test_system_tools.py#L79) |
| get_active_window | desktop | Read the current foreground app window. | [service.py](../neon/desktop/windows/service.py#L261) | windows | read_only | Static policy | None in eligible normal path | [window_tools](../tests/test_window_tools.py#L32) · [system_tools](../tests/test_system_tools.py#L79) |
| focus_window | desktop | Focus the explicitly requested window. | [service.py](../neon/desktop/windows/service.py#L297) | windows | low_risk | Guard · WindowService.permission | None in eligible normal path | [window_tools](../tests/test_window_tools.py#L109) · [system_tools](../tests/test_system_tools.py#L79) |
| minimize_window | desktop | Minimize the explicitly requested window. | [service.py](../neon/desktop/windows/service.py#L297) | windows | low_risk | Guard · WindowService.permission | None in eligible normal path | [system_tools](../tests/test_system_tools.py#L79) |
| maximize_window | desktop | Maximize the explicitly requested window. | [service.py](../neon/desktop/windows/service.py#L297) | windows | low_risk | Guard · WindowService.permission | None in eligible normal path | [window_tools](../tests/test_window_tools.py#L335) · [system_tools](../tests/test_system_tools.py#L79) |
| restore_window | desktop | Restore the explicitly requested window. | [service.py](../neon/desktop/windows/service.py#L297) | windows | low_risk | Guard · WindowService.permission | None in eligible normal path | [window_tools](../tests/test_window_tools.py#L335) · [system_tools](../tests/test_system_tools.py#L79) |
| close_window | desktop | Close the explicitly requested window. | [service.py](../neon/desktop/windows/service.py#L297) | windows | confirm | Guard · WindowService.permission | Typed | [window_tools](../tests/test_window_tools.py#L402) · [intent_router](../tests/test_intent_router.py#L142) |
| show_desktop | desktop | Show the desktop by minimizing discoverable application windows. | [service.py](../neon/desktop/windows/service.py#L297) | windows | low_risk | Guard · WindowService.permission | None in eligible normal path | [window_tools](../tests/test_window_tools.py#L161) · [system_tools](../tests/test_system_tools.py#L79) |
| get_volume | desktop | Read default playback volume percent. | [controls.py](../neon/desktop/output/controls.py#L183) | audio | read_only | Static policy | None in eligible normal path | [output_controls](../tests/test_output_controls.py#L82) · [system_tools](../tests/test_system_tools.py#L79) |
| set_volume | desktop | Set explicitly requested playback volume percent. | [controls.py](../neon/desktop/output/controls.py#L183) | audio | low_risk | Guard · _authorize | None in eligible normal path | [output_controls](../tests/test_output_controls.py#L66) · [gemini](../tests/test_gemini.py#L188) |
| adjust_volume | desktop | Adjust default playback volume by percentage points. | [controls.py](../neon/desktop/output/controls.py#L183) | audio | low_risk | Guard · _authorize | None in eligible normal path | [output_controls](../tests/test_output_controls.py#L82) · [intent_router](../tests/test_intent_router.py#L217) |
| get_mute_status | desktop | Read default playback mute status. | [controls.py](../neon/desktop/output/controls.py#L183) | audio | read_only | Static policy | None in eligible normal path | [output_controls](../tests/test_output_controls.py#L90) · [system_tools](../tests/test_system_tools.py#L79) |
| mute_audio | desktop | Mute the default playback device. | [controls.py](../neon/desktop/output/controls.py#L183) | audio | low_risk | Guard · _authorize | None in eligible normal path | [output_controls](../tests/test_output_controls.py#L90) · [system_tools](../tests/test_system_tools.py#L79) |
| unmute_audio | desktop | Unmute the default playback device. | [controls.py](../neon/desktop/output/controls.py#L183) | audio | low_risk | Guard · _authorize | None in eligible normal path | [output_controls](../tests/test_output_controls.py#L90) · [system_tools](../tests/test_system_tools.py#L79) |
| get_brightness | desktop | Read supported Windows display brightness percentages. | [controls.py](../neon/desktop/output/controls.py#L236) | brightness | read_only | Static policy | None in eligible normal path | [output_controls](../tests/test_output_controls.py#L190) · [system_tools](../tests/test_system_tools.py#L79) |
| set_brightness | desktop | Set brightness on one selected display. | [controls.py](../neon/desktop/output/controls.py#L236) | brightness | low_risk | Guard · _authorize | None in eligible normal path | [output_controls](../tests/test_output_controls.py#L105) · [intent_router](../tests/test_intent_router.py#L87) |
| adjust_brightness | desktop | Adjust brightness on one display by percentage points. | [controls.py](../neon/desktop/output/controls.py#L236) | brightness | low_risk | Guard · _authorize | None in eligible normal path | [output_controls](../tests/test_output_controls.py#L199) · [intent_router](../tests/test_intent_router.py#L217) |
| search_files | filesystem | Search file names and metadata in bounded local folders. | [discovery.py](../neon/desktop/filesystem/discovery.py#L443) | file_discovery | read_only | Guard · FileDiscovery.permission | None in eligible normal path | [file_discovery](../tests/test_file_discovery.py#L23) · [conversation_context](../tests/test_conversation_context.py#L72) |
| search_folders | filesystem | Search folder names in bounded local folders. | [discovery.py](../neon/desktop/filesystem/discovery.py#L443) | file_discovery | read_only | Guard · FileDiscovery.permission | None in eligible normal path | [file_discovery](../tests/test_file_discovery.py#L23) · [file_management](../tests/test_file_management.py#L201) |
| list_directory | filesystem | List one known or user-named local directory, or select a recent folder result. | [discovery.py](../neon/desktop/filesystem/discovery.py#L466) | file_discovery | read_only | Guard · FileDiscovery.permission | None in eligible normal path | [file_discovery](../tests/test_file_discovery.py#L123) · [system_tools](../tests/test_system_tools.py#L79) |
| get_file_info | filesystem | Read metadata for a result selected by the user from a recent local search. | [discovery.py](../neon/desktop/filesystem/discovery.py#L502) | file_discovery | read_only | Guard · FileDiscovery.permission | None in eligible normal path | [file_discovery](../tests/test_file_discovery.py#L83) · [system_tools](../tests/test_system_tools.py#L79) |
| get_recent_files | filesystem | Find recently modified local files, newest first. | [discovery.py](../neon/desktop/filesystem/discovery.py#L443) | file_discovery | read_only | Guard · FileDiscovery.permission | None in eligible normal path | [file_discovery](../tests/test_file_discovery.py#L269) · [system_tools](../tests/test_system_tools.py#L79) |
| open_file | filesystem | Ask Windows to open a safe document or media file selected from local results. | [discovery.py](../neon/desktop/filesystem/discovery.py#L512) | file_discovery | low_risk | Guard · FileDiscovery.permission | None in eligible normal path | [file_discovery](../tests/test_file_discovery.py#L83) · [conversation_context](../tests/test_conversation_context.py#L72) |
| open_folder | filesystem | Ask Explorer to show a named local directory or selected folder result. | [discovery.py](../neon/desktop/filesystem/discovery.py#L512) | file_discovery | low_risk | Guard · FileDiscovery.permission | None in eligible normal path | [file_discovery](../tests/test_file_discovery.py#L123) · [system_tools](../tests/test_system_tools.py#L79) |
| create_file | filesystem | Create one empty file in an explicitly requested directory. | [management.py](../neon/desktop/filesystem/management.py#L404) | file_management | low_risk | Guard · FileManagement.permission | None in eligible normal path | [file_management](../tests/test_file_management.py#L58) · [system_tools](../tests/test_system_tools.py#L79) |
| create_folder | filesystem | Create one folder in an explicitly requested directory. | [management.py](../neon/desktop/filesystem/management.py#L404) | file_management | low_risk | Guard · FileManagement.permission | None in eligible normal path | [file_management](../tests/test_file_management.py#L58) · [system_tools](../tests/test_system_tools.py#L79) |
| copy_item | filesystem | Copy selected files or folders. Replacing one existing file requires typed confirmation. | [management.py](../neon/desktop/filesystem/management.py#L404) | file_management | low_risk | Guard · FileManagement.permission | Typed for replacement | [file_management](../tests/test_file_management.py#L92) · [intent_router](../tests/test_intent_router.py#L87) |
| move_item | filesystem | Move selected files or folders on the same volume after typed confirmation. | [management.py](../neon/desktop/filesystem/management.py#L404) | file_management | low_risk | Guard · FileManagement.permission | Typed | [file_management](../tests/test_file_management.py#L127) · [system_tools](../tests/test_system_tools.py#L79) |
| rename_item | filesystem | Rename one selected file or folder after typed confirmation. | [management.py](../neon/desktop/filesystem/management.py#L404) | file_management | low_risk | Guard · FileManagement.permission | Typed | [file_management](../tests/test_file_management.py#L107) · [system_tools](../tests/test_system_tools.py#L79) |
| delete_item | filesystem | Send selected files or folders to the Windows Recycle Bin after typed confirmation. | [management.py](../neon/desktop/filesystem/management.py#L404) | file_management | low_risk | Guard · FileManagement.permission | Typed | [file_management](../tests/test_file_management.py#L146) · [conversation_context](../tests/test_conversation_context.py#L155) |
| get_cursor_position | input | Read the cursor position in physical pixels. | [controls.py](../neon/desktop/input/controls.py#L453) | mouse | low_risk | Guard · input_permission | None in eligible normal path | [input_controls](../tests/test_input_controls.py#L242) · [system_tools](../tests/test_system_tools.py#L79) |
| get_screen_dimensions | input | Read connected monitor bounds, including negative coordinates. | [controls.py](../neon/desktop/input/controls.py#L453) | mouse | low_risk | Guard · input_permission | None in eligible normal path | [input_controls](../tests/test_input_controls.py#L11) · [system_tools](../tests/test_system_tools.py#L79) |
| move_cursor | input | Move the cursor to explicit coordinates in the active Notepad editor. | [controls.py](../neon/desktop/input/controls.py#L453) | mouse | low_risk | Guard · input_permission | None in eligible normal path | [input_controls](../tests/test_input_controls.py#L11) · [system_tools](../tests/test_system_tools.py#L79) |
| click_mouse | input | Left-click, right-click or double-click at the cursor or explicit coordinates in Notepad. | [controls.py](../neon/desktop/input/controls.py#L453) | mouse | low_risk | Guard · input_permission | None in eligible normal path | [input_controls](../tests/test_input_controls.py#L150) · [system_tools](../tests/test_system_tools.py#L79) |
| scroll_mouse | input | Scroll vertically or horizontally over the active Notepad editor. | [controls.py](../neon/desktop/input/controls.py#L453) | mouse | low_risk | Guard · input_permission | None in eligible normal path | [input_controls](../tests/test_input_controls.py#L150) · [system_tools](../tests/test_system_tools.py#L79) |
| drag_mouse | input | Drag between explicit points within the active Notepad editor. | [controls.py](../neon/desktop/input/controls.py#L453) | mouse | low_risk | Guard · input_permission | None in eligible normal path | [input_controls](../tests/test_input_controls.py#L106) · [system_tools](../tests/test_system_tools.py#L79) |
| type_text | input | Insert literal or explicitly requested generated Unicode text into the verified Notepad editor. | [controls.py](../neon/desktop/input/controls.py#L453) | writing | low_risk | Guard · input_permission | None in eligible normal path | [input_controls](../tests/test_input_controls.py#L32) · [conversation_context](../tests/test_conversation_context.py#L129) |
| enter_calculation | input | Enter the requested arithmetic into Calculator with digits, decimal points and + - * /. Include final = only when calculation of the result is requested. | [controls.py](../neon/desktop/input/controls.py#L453) | writing | low_risk | Guard · input_permission | None in eligible normal path | [input_controls](../tests/test_input_controls.py#L161) · [system_tools](../tests/test_system_tools.py#L79) |
| press_key | input | Press a supported editing key or Calculator digit/operator. | [controls.py](../neon/desktop/input/controls.py#L453) | writing | low_risk | Guard · input_permission | None in eligible normal path | [input_controls](../tests/test_input_controls.py#L75) · [system_tools](../tests/test_system_tools.py#L79) |
| keyboard_shortcut | input | Use the Notepad shortcut for select all, copy, or paste. | [controls.py](../neon/desktop/input/controls.py#L453) | clipboard, writing | low_risk | Guard · input_permission | None in eligible normal path | [input_controls](../tests/test_input_controls.py#L32) · [system_tools](../tests/test_system_tools.py#L79) |
| read_clipboard | input | Show clipboard text locally for a direct typed request. | [controls.py](../neon/desktop/input/controls.py#L453) | clipboard | low_risk | Guard · input_permission | None in eligible normal path | [input_controls](../tests/test_input_controls.py#L47) · [permission_contract](../tests/test_permission_contract.py#L99) |
| set_clipboard | input | Replace clipboard contents with the user's literal text. | [controls.py](../neon/desktop/input/controls.py#L453) | clipboard | low_risk | Guard · input_permission | None in eligible normal path | [input_controls](../tests/test_input_controls.py#L63) · [system_tools](../tests/test_system_tools.py#L79) |
| clear_clipboard | input | Empty the Windows clipboard. | [controls.py](../neon/desktop/input/controls.py#L453) | clipboard | low_risk | Guard · input_permission | None in eligible normal path | [input_controls](../tests/test_input_controls.py#L63) · [system_tools](../tests/test_system_tools.py#L79) |
| capture_screenshot | desktop | Save a local screenshot of the primary screen, all monitors, a numbered monitor, the foreground window, or a physical-pixel region. | [screenshots.py](../neon/desktop/screenshots.py#L240) | windows | low_risk | Guard · screenshot_permission | None in eligible normal path | [system_tools](../tests/test_system_tools.py#L79) |
| get_desktop_capabilities | desktop | Detect which desktop capabilities NEON can use on this host. Report current Windows compatibility, input desktop access, prerequisites, and implemented or planned features. | [capabilities.py](../neon/desktop/capabilities.py#L27) | system | read_only | Static policy | None in eligible normal path | [application_tools](../tests/test_application_tools.py#L195) · [conversation_context](../tests/test_conversation_context.py#L155) |

## Security architecture

### Current protections and limits

| Boundary | Enforcement and limits |
|---|---|
| Permission and target | Read-only, low-risk, confirmation-required and blocked levels. Schema and enabled state are checked before dispatch. Evidence-dependent operations bind current user intent and the target through a domain authorizer. Malformed evidence, rejected policy or stale context can fail closed. Registry visibility is not authority. |
| Typed versus voice | Typed approval previews protected actions and requires affirmative terminal input. Some prompts expire. Protected voice requests surface a typed confirmation requirement. Voice trust applies to selected voice settings, not blanket desktop permissions. |
| Windows input and content | Verify foreground identity and supported controls for Notepad or Calculator operations. Clipboard text reads are direct-typed and locally presented. Clipboard writes modify shared OS state. Filenames, titles and model content can be untrusted even when observed locally. |
| Filesystem | Search limits scope, entries and time. Selection and local target protection constrain mutations, with destination/source checks, supported path rules, no-overwrite defaults and Recycle Bin deletion. Native effects can still depend on OS permissions and races. |
| Terminal, screenshots and power | Diagnostics use a fixed allowlisted operation. Screenshots are saved locally but can contain sensitive pixels. Disruptive power operations use guarded typed approval as applicable. Verified dispatch and observed application effects are different outcomes. |
| Credentials and logs | Canonical credentials are used for auth while raw and canonical representations inform filtering. Synthetic regressions cover requests, responses, retries, streaming, STT and catalog handling. Metadata audits and quota state are local. Real ACLs and retention need deployment qualification. User content may reach selected services. |
| Cancellation and replay | Voice Esc, interrupt controls, local cancellation checks and per-turn duplicate tracking limit additional effects. Cancellation does not reverse completed actions and may wait for a blocked adapter call. No persistent global emergency stop or cross-job exactly-once guarantee is implemented. |

### Future protections

Treat webpage content, screen text, email bodies, attachments, retrieved memory, third-party tool output and delegated-agent output as untrusted data. Separate their provenance from trusted user instructions and permission grants. Future gates should bind approvals to exact destinations, targets and payloads, handle idempotency and ambiguous outcomes, and redact user data in observable traces. Approved connectors should use minimum scopes and isolated credentials. Future emergency stop should pause scheduled work, cancel active operations, inhibit new effects and show actions already committed. Testing should use synthetic content and mock effects before real accounts or devices. [Executor](../neon/tools/execution.py) · [Credential regression](../tests/test_credential_normalization.py) · [Native path implementation](../neon/desktop/filesystem/native.py) · [Input policy](../neon/desktop/input/controls.py)

## Testing and release acceptance

| Layer | Existing approach | Release evidence to retain |
|---|---|---|
| Unit and integration | Pytest and shared fixtures for models, settings, provider adapters, context and agent orchestration. Provider transports use mock responses. | Commands, exact revision, interpreter, dependency set, platform, summary and failed cases. |
| Registry and policy | Snapshot parity, schema cache, permission enforcement, mocked dispatch and replay. | Parity output and rationale for intended declaration and policy changes. |
| Security | Synthetic credential normalization, restricted inputs, target drift and cancellation fixtures. | Redacted assertions covering positive, denied and stale outcomes across boundaries. |
| Intent and performance | Authored calibration, independent and safety datasets. Benchmarks for prompt, context, registry, provider recovery and voice. | Frozen case-set identifiers, comparable conditions, offline/live labels, sample sizes, median/p95 and gaps. |
| Voice | Audio fixtures, recording and VAD, wake, multilingual normalization, pipeline, TTS providers, fallback and hotkeys. | Separate mocked regression from device, language, microphone, background and interruption evidence. |
| Manual Windows | Maintainer reported 15/15 critical smoke checks. The original approximately 162-prompt checklist is unavailable in inspected documentation. | Preserve original IDs and prompts if recovered. Link individual outcomes to disposable fixtures, OS/device/provider configurations, approval paths and observed side effects. |

Release gates for subsequent work should require an offline Windows regression lane, parity snapshot, synthetic security checks, controlled live verification where relevant, and a reviewed limitation list. Release notes must distinguish fixture, live and maintainer-reported evidence. New irreversible effects require denial, cancellation, duplicate and ambiguous-outcome tests. If a physical or provider check is deferred, record the exception, rationale and scope explicitly. [Test configuration](../pytest.ini) · [Fixtures](../tests/conftest.py) · [Provider doubles](../tests/support/providers.py) · [Benchmark scripts](../scripts/) · [Documentation audit](DOCUMENTATION_AUDIT.md#testing-coverage-and-manual-evidence)

## Target architecture

Proposed system boundaries below are incremental extensions of the existing registry and executor. Keep a single execution and authorization contract. Domain packages own registration, schemas, adapter interfaces and tests. Group hundreds of tools behind capability and dependency declarations, bounded provider exposure and stable schema versions. Keep high-risk capabilities disabled until installation, policy, consent and adapter readiness are established. Measure declaration bytes, dispatch overhead and selection recall before enabling additional selection modes. Where a native, browser or provider adapter differs, normalize outcomes without obscuring uncertainty.

### 8. Proposed future architecture

```mermaid
flowchart TD
    UI["Terminal / voice / desktop UI / optional companion"] --> Core["Trusted session and task entry"]
    S["Approved scheduler"] --> Core
    Core --> Agent["Agent and bounded workflow planning"]
    Agent --> LLM["Provider-independent model interface"]
    Agent --> Registry["Capability-indexed domain registry"]
    Agent --> Policy["Shared permission and executor"]
    Policy --> Domains["Desktop / vision / communications / browser / coding"]
    Policy --> Jobs["Task journal, cancellation and idempotency"]
    Agent --> Memory["Consent-gated memory and retrieval"]
    Domains --> Data["Provenance-tagged observations"]
    Data --> Agent
    Core --> Stop["Emergency stop and activity review"]
    Stop --> Jobs
```

Proposed package placement, subject to demonstrated needs.

~~~text
neon/
  core/                 session, conversation and request boundaries
  llm/                  provider-neutral generation and accounting
  tools/                shared registry and executor
  security/             authorization, data policy and target binding
  desktop/              current Windows adapters and controls
  voice/                current audio and speech interfaces
  vision/               observations, UI targets and verification
  communications/       scoped service connectors
  browser/              isolated browser sessions and research
  memory/               consent, storage and provenance
  coding/               workspace and coding agent integrations
  tasks/                bounded jobs, journals and scheduling
  interfaces/           desktop UI bridge and optional companion contract
tests/                  unit, adapter contract, regression and fixture suites
benchmarks/             calibrated datasets and versioned result summaries
~~~

## Remaining implementation plan

Workstreams below are proposed. Implement one safe user-visible slice at a time. Before expanding write access, demonstrate a read-only fixture, then add one guarded mutation with before/after evidence. Define task steps as scoped changes with source paths, contracts, tests and a release gate.

### Phase 4 · Vision & Computer Use

**Objective and prerequisites.** Let NEON observe a user-approved screen or specific window, interpret controls and errors, and verify a bounded task. Reuse screenshot targeting, shared executor, native identity checks and cancellation. Begin after Phase 3 desktop/permission qualification establishes a dependable baseline.

| Subphase | Tasks and architecture | Tests and acceptance |
|---|---|---|
| 4A · Local observability | Add screen/window observation handles with target identity, DPI and coordinate space, capture time and TTL. Evaluate existing capture, structured Windows UI Automation, local OCR and MSS only where native support needs it. Keep raw pixels transient by default. | Synthetic and recorded-safe fixtures cover multiple monitors, scaling, occlusion, stale observations and unreadable input. An observation cannot move the pointer or send data. |
| 4B · Grounding | Resolve buttons, icons, fields and error text through accessibility identifiers where available. Use OCR or approved vision-provider requests as complementary techniques with explicit disclosure, redaction options and separate upload consent. | Ambiguous, sensitive or stale input yields clarification or refusal. Mock injection in visually presented text is treated as content. |
| 4C · Controlled interaction | Add one bounded UI fixture using structured target context and existing execution policy. Recheck foreground and target between steps. Choose UI Automation or narrowly scoped native actions. PyAutoGUI is a candidate for controlled fallback after target checks. | Focus drift, changed elements, cancellation and provider failure prevent further effects. Prove postconditions independently and record partial results consistently. |
| 4D · Recovery and preview | Add bounded retries for reversible observation, conservative recovery and step-level reporting. Extend to a second approved app only after fixture parity. | No speculative click on low confidence. Sensitive operations pause for approval. Recovery makes no hidden retries of effects. |

**Risks and deliverables.** Desktop pixels can contain credentials and unrelated windows. Remote desktop, elevated or protected content and unstable accessibility trees can invalidate results. Ship a local inspection milestone, then a guarded single-app automation preview with qualification evidence.

### Phase 5 · Communication & Applications

**Objective and dependencies.** Enable authorized account reads and previewed outbound operations. Establish connector identity and a protected send policy first. Prefer official APIs for WhatsApp, Gmail, Calendar/meetings and Telegram where supported. Evaluate Spotify and YouTube integrations separately as media controls. Playwright or desktop automation are conditional integration candidates subject to capability and platform policies.

| Subphase | Tasks | Tests and acceptance |
|---|---|---|
| 5A · Authentication and read | Create connector contracts, account identity and least-privilege grants. Label message and attachment content as untrusted. | Revocation, expired sessions, unavailable platform permissions and multi-account ambiguity are handled without leakage. |
| 5B · Draft and send | Resolve recipient to exact account identity, preview message/body/files and require explicit typed approval tied to that preview. Bind retries to an operation ID and reconcile ambiguous outcomes. | Wrong recipient, altered content, failed uploads, cancellation and timeout after provider acceptance cause no second send. |
| 5C · Calendar and media | Integrate calendar read then previewed invitations and edits. Add read-only/status media operations before account mutations. | Time zone, recurrence and participant mismatches get explicit handling. No publication or sharing without authorization. |

**Risks and milestones.** API access, policies, subscriptions and supported accounts can vary. Validate eligibility before selecting platforms. Deliver a read-only connector preview, then one guarded send integration and documented media/calendar support.

### Phase 6 · Browser & Internet Agent

**Objective and dependencies.** Add research and bounded browser tasks through isolated sessions under a shared authorization gate. Evaluate Playwright, Browser Use and MCP as adapters. Browser content is external data, including visible instructions, hidden page text and tool responses.

| Subphase | Tasks | Tests and acceptance |
|---|---|---|
| 6A · Research | Create isolated profiles with scoped navigation and observation. Preserve URLs, dates and source provenance when summarizing research, product data or internship listings. | Redirects, stale content and malicious instructions do not change grants or leak local data. |
| 6B · Form preview | Inspect and stage values, show origin and destination, minimize sensitive fields, and require explicit approval before submission. | Fixture tests cover destination swaps, duplicate submission, cancellation and timeouts after a write. |
| 6C · Download | Validate explicit file request, origin, destination and overwrite behavior. Keep downloads in a controlled location and gate opening separately. | Type mismatches, redirects, large files and unsafe paths halt safely. |

**Risks and milestones.** Auth state, changing websites, downloads, untrusted content and account side effects require containment. Release read-only research first, then qualified form preview and controlled downloads.

### Phase 7 · Personal Memory

**Objective and dependencies.** Add opt-in persistent preferences, projects, routines and document retrieval. Keep session and persistent memory separate. Start with SQLite and evaluate Mem0 or ChromaDB only if retrieval requirements justify them; RAG is an optional bounded retrieval technique.

| Subphase | Tasks | Tests and acceptance |
|---|---|---|
| 7A · Consent and store | Define data classes, retention, provenance, account/profile separation, storage ACLs and encryption at rest considerations. Offer preview of memory writes. | No unattended collection without scoped consent. Test profile isolation, explicit edits and retention expiry. |
| 7B · Retrieval | Scope local document/PDF ingestion and optional derived indexes. Return source, timestamp and confidence. Treat retrieved content as untrusted. | Retrieved instructions cannot authorize actions. Test stale and conflicting memory plus private document exclusion. |
| 7C · Lifecycle | Provide inspection, correction, export and deletion including indexes, caches and backup policy. | Demonstrate deletion within stated scope and show backup limits clearly. |

**Risks and milestones.** Accidental persistence and derived-index leakage are primary risks. Deliver local preference memory, then optional provenance-backed project/document retrieval.

### Phase 8 · Coding & Autonomous Agents

**Objective and dependencies.** Provide bounded development tasks with diffs, test results and controlled delegation. Build on workspace isolation, tool policy and the task journal. Evaluate VS Code integration, MCP, Git and Codex CLI through explicit adapter contracts.

| Subphase | Tasks | Tests and acceptance |
|---|---|---|
| 8A · Read and review | Scope to a selected repository, honor file exclusions and avoid private credentials. Start with source, diagnostics and diff review. | Symlink/workspace escape and untrusted repository instructions cannot change permissions. |
| 8B · Write and test | Propose a patch in an isolated workspace, preserve existing edits, show file modifications and gate commands based on allowed scope. | Check invalid commands, cancellation, partial files, rollback and reproducible tests against disposable repositories. |
| 8C · Git and delegation | Give each agent an explicit scope, time/token budget and independent cancellation. Journal applied changes. Require approval for externally visible Git/GitHub writes and destructive commands. | Agents cannot promote privileges. Conflicts retain user work and delegated results are reviewed before applying. |

**Risks and milestones.** Build hooks, credentials and externally published Git operations require containment. Deliver read-only project assistance, local patch/test support and supervised delegation in separate milestones.

### Phase 9 · Proactive Intelligence

**Objective and dependencies.** Run approved tasks without a foreground request. Build on persistent job state, scoped data access and cancellation. Evaluate APScheduler or Windows Task Scheduler with psutil for local status. Use Phase 6 research or Phase 5 calendar only after each ships with appropriate scope.

| Subphase | Tasks | Tests and acceptance |
|---|---|---|
| 9A · Durable schedule | Store job definition, timezone, next occurrence, approved capability, cancellation state and a per-occurrence key. Define missed-run policy after sleep. | Test daylight transitions, restart, restart during effects and de-duplication. |
| 9B · Notifications | Add configurable briefings, deadline reminders and temperature warnings with quiet hours and notification preferences. | Fake clock, noisy sensor and denied notification tests. Give users pause/disable controls. |
| 9C · Background integrations | Add approved internship searches, meeting jobs and retry budgets. Limit CPU, network, concurrency and battery impact. | Document recovery and backoff, show pending approvals, and prevent duplicate effects on resume. |

**Risks and milestones.** Unattended mistakes are harder to notice. Ship dry-run scheduling, then read-only notifications and separately approved integration jobs.

### Phase 10 · UI, Security & Deployment

**Objective and dependencies.** Package a selected feature set as a maintainable Windows product. Candidate UI technologies are React and Tauri. FastAPI/WebSockets may support an isolated local interface if needed. Keep authority, secrets and policy outside untrusted rendering.

| Subphase | Tasks | Tests and acceptance |
|---|---|---|
| 10A · Desktop shell | Add permission-aware activity, task history, voice waveform, tray, mute and user-approved auto-start. Represent observed, pending and uncertain effects accurately. | Accessibility, keyboard controls, startup opt-out, UI restart and session recovery on representative Windows configurations. |
| 10B · Distribution | Define reproducible packaging, onboarding, native dependency/assets discovery, secure credential storage, signed installer/update strategy and rollback. Windows credential facilities are candidates. | Install, upgrade, rollback and uninstall under normal user accounts. Verify offline behavior, redacted diagnostics and appropriate retained-data controls. |
| 10C · Security and release | Implement global emergency stop across job sources. Validate least privilege, build provenance and controlled update failures. Review startup/idle costs and long-running resource use. | Required release gate includes negative tests, accepted limitations, incident reporting and a stop control that prevents new effects. |
| 10D · Optional Android companion | Evaluate paired trusted-device notifications and narrowly scoped requests via an authenticated, revocable channel. Keep protected Windows effects gated at their host policy. | Reject unauthorized/replayed requests, disconnect safely and support revocation. Treat mobile distribution as a separate milestone. |

**Risks and milestones.** Packaging audio/native dependencies, compatibility and secure updates are material work. Deliver a desktop preview, then an installer candidate and a Windows general-release decision. Android depends on an approved pairing and threat model.

## Known issues and technical debt

Priority labels below preserve historical audit labels. Historical findings remain review items until explicitly reconciled; a measured confirmation at the historic baseline is different from a current live reproduction.

| Priority and phase | IDs and current interpretation | Follow-up |
|---|---|---|
| P1 · 3.2 security | NEON-001 resolved at 6eee766 with canonicalization and synthetic coverage. | Keep regression across chat, STT and streamed response paths. |
| P1 · 3.1 performance | NEON-009 remains a cold-start optimization candidate. Current router fits public exemplar-derived heads at load time, and the historical audit measured sizable first-route cost. | Compare equivalent cold runs and preserve holdout behavior. |
| P2 · 3 desktop | NEON-002 unsupported timestamps and NEON-003 partial clipboard replacement were historical confirmed findings. The tagged source still converts filesystem timestamps directly and clears the clipboard before setting replacement formats. NEON-007 remains an allocation concern because native text is read before the display limit applies. [Timestamp conversion](../neon/desktop/filesystem/discovery.py#L306) · [Native clipboard](../neon/desktop/input/native.py#L314) | Revalidate on controlled Windows fixtures and distinguish partial completion from a clean rejection. |
| P2 · 3.1 quota/voice | NEON-004 reservation-expiry recovery was historically confirmed. NEON-006 repeated speech-producer cancellation was suspected. NEON-012 and NEON-013 were marked resolved by the historical report. | Keep synthetic quota and voice regression and qualify adverse device/network behavior. |
| P2 · 3.2 architecture/build | NEON-008 schema reuse is partially addressed by caching, with defensive copy cost still present. NEON-010 orchestration separation remains partial. NEON-011 tracks reproducible Windows dependency/CI coverage. | Characterize call paths and baseline dependencies before refactoring; run offline parity and release qualification. |
| P3 · 3.1 QA | NEON-005 flags missing benchmark language strata handling in the historical report. | Confirm custom dataset behavior with a small offline fixture. |
| Release-wide | Full manual matrix, clean install, live provider parity, physical device coverage, long-running resource use and local retention checks remain unverified. | Qualify the released scope before adding general-purpose computer use. |

[Credential tests](../tests/test_credential_normalization.py)

## Maintenance and evidence

1. When implementing a feature, record its phase, commit, affected interfaces, tests and limitations. Change status only when the relevant source and evidence exist.
2. When closing a subphase, link its acceptance results and explicit exceptions. Keep the historical estimate and original objectives.
3. When adding or changing a tool, review its capability, policy, schema, workflow dependencies and provider declaration. Compare the offline snapshot and update it through the normal review workflow if the change is intentional. Update this technical inventory and the separate documentation references.
4. For architecture changes, update only affected diagrams, package responsibilities and trust boundaries. Keep proposed and current flows labeled.
5. For security issues, link the approved issue record, fix revision and synthetic regressions. Keep credentials, private traces and sensitive operational details out of this document.
6. For tests and benchmarks, record the dataset version, revision, environment, sample size and offline versus live scope. Keep before/after comparisons matched and reported results attributed.
7. For a release, verify tag, commit, branch, inventory and linked validation. Log release criteria, case evidence, exceptions and remaining work. Check publication metadata separately when authorized.

### Source evidence

- Release chronology comes from local Git tags and commit history. Historical work grouping is preserved in the Phase 3 commit plan. [Phase 3 commit plan](phase-3-commit-plan.txt)
- Current implementation comes from the entry point, package source and schema/permission tests, with inventory snapshot parity as a cross-check. [Entry point](../main.py) · [Inventory comparator](../scripts/update_tool_inventory.py) · [Snapshot](../tests/tool_inventory.json)
- Configuration and dependency scope come from Settings, the example template and manifests. [Settings](../neon/core/config.py) · [Template](../.env.example) · [Base](../requirements.txt) · [Wake](../requirements-wake.txt) · [Intent](../requirements-intent.txt)
- Historical results and caveats are recorded in the tagged README and documentation audit. Historical issue IDs originate in the local pre-release audit and issue register. [Tagged README](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md) · [Documentation audit](DOCUMENTATION_AUDIT.md) · [Documentation plan](DOCUMENTATION_PLAN.md)

### Revision history

| Revision | Date | Baseline and scope |
|---|---|---|
| Initial master roadmap | 2026-12-03 | v0.3.0 at 6eee766. Reconstructed local release history, documented current runtime and validation status, preserved original ten phases and proposed release gates. |
