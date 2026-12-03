# NEON documentation and user experience audit

Phase 3.3.1 · v0.3.0 · main · 6eee766728e63a017585e16746a5bd1a6d8ea053

## Executive summary

The offline source-built registry matches the snapshot at 64 tools and four workflows. README supplies a starting path for typed chat. First-time voice and desktop users must combine several sections to understand prerequisites, consent, target selection and recovery. The standalone manual should guide users from first typed reply to increasingly sensitive actions.

The maintainer reports 1,334 automated passes and 15/15 critical smoke checks. This audit verified the inventory offline. Case-level Windows results and comprehensive manual acceptance remain UNVERIFIED.

## Repository component map

| Area | Paths and responsibility |
|---|---|
| Startup | main.py loads configuration and wires the console, provider router, agent, tool executor and voice. |
| Core | neon/core contains agent.py, agent_request.py, agent_response.py, conversation_context.py, prompts.py and config.py. |
| Tools | neon/tools/builtin.py composes domain registrations. registry.py defines declarations and execution.py validates and dispatches calls. |
| Authorization | neon/security/permissions.py, neon/tools/execution.py and domain callbacks share policy enforcement. |
| Desktop | neon/desktop contains applications, windows, filesystem, input and output packages plus power, screenshots, terminal and capability probes. |
| Workflows | neon/core/agent.py and neon/desktop/intents.py orchestrate bounded desktop actions. neon/desktop/filesystem/workflow.py supports contextual file operations. |
| Language models | neon/llm contains Gemini, Groq and OpenRouter adapters, router, limits, diagnostics and token accounting. |
| Voice | neon/voice contains CLI, recorder, devices, VAD, wake, pipeline, Groq STT, local normalization, Edge and SAPI TTS. |
| Intent | neon/intent contains pinned assets, local router, selection and examples. |
| Setup | .env.example, .gitignore, requirements.txt, requirements-intent.txt, requirements-wake.txt and scripts/setup_intent_model.py exist. |
| Validation | pytest.ini, tests/, tests/tool_inventory.json, scripts/ and benchmarks/ exist. Benchmark tooling covers intent, context, declarations, provider and voice timing. |
| Existing documentation | README.md and docs/phase-3-commit-plan.txt are tracked. v0.3.0 points to HEAD. All requested discovery paths exist. No tracked root CHANGELOG.md, CONTRIBUTING.md or SECURITY.md, or docs/ROADMAP.md or docs/MANUAL_TEST_CASES.md was found. |

## Installation audit

From the repository root on Windows, use the documented PowerShell sequence.

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe main.py
~~~

Copy the template on a fresh install and fill in the selected provider configuration before starting. Keep the real values local. Python 3.12 is the README recommendation. An exact enforced interpreter minimum and full version matrix are UNVERIFIED. The explicit executable avoids activation. The optional PowerShell activation command is .\.venv\Scripts\Activate.ps1 and depends on host execution policy.

requirements.txt lists google-genai, Pydantic, HTTPX, dotenv, Rich, prompt-toolkit, psutil, pytest, sounddevice, WebRTC VAD wheels, indic-transliteration, Edge TTS, miniaudio and Windows-only pywin32. See the requirements files for exact pins and ranges. Common setup blockers include a missing Python launcher, dependency wheel incompatibility, wrong working directory, invalid model or quota configuration, and missing credentials.

For voice, identify the microphone with /voice devices, enable recording with /voice on, configure Groq STT and enable NEON_STT_CLOUD_ENABLED, then authorize /voice stt on and start with /voice start. Startup --voice invokes the same prerequisites. A speaker is needed for audible playback. An authorized input and Windows microphone access are needed for recording. Text can remain available without speech playback. Conversational providers, Groq STT and Edge TTS need internet. Capture, VAD, wake, transliteration, SAPI synthesis and native handlers have local components. No offline conversational or transcription backend was found.

Optional wake setup uses requirements-wake.txt and local data/wake/hey_neon.onnx, melspectrogram.onnx and embedding_model.onnx. Follow the pinned acquisition procedure in README and use 16 kHz for wake. Optional intent setup installs requirements-intent.txt and runs python -m scripts.setup_intent_model in the environment. The script downloads and verifies the pinned model_quint8_avx2.onnx and tokenizer.json. Windows x64 AVX2 is the documented optional-model target. Runtime does not download these assets.

No general administrator requirement or minimum CPU, RAM or GPU specification is established. A normal interactive Windows account and access to the relevant programs, devices and paths are needed. Elevation boundaries and Windows policy may still block specific actions. Clean installation, dependency resolution, live endpoints and device compatibility remain UNVERIFIED.

[Windows setup](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L87) · [Wake setup](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L1215) · [Intent setup](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L1489) · [Voice start](../neon/voice/cli.py#L430)


## Configuration inventory

Process variables override dotenv values. This lists the application allowlist and Python defaults. The supplied template sets different model values and puts OpenRouter ahead of Groq. The unset fallback order is Gemini, Groq, OpenRouter. Wake threshold is 0.40 within 0.20–0.95. Spoken length defaults and caps at 600. STT/TTS language modes are auto, en, hi and hinglish. TTS providers are edge and sapi. TTS voice IDs must match the configured identifier pattern. Rate and pitch accept integers −50 to 50, volume 0 to 100, and TTS timeout 1 to 60 seconds. Quota profiles require a model, scope and free-tier/tool verification booleans, with optional capacity, budget and reset attributes. Shared Gemini profiles must identify the same project. No obsolete template field was found. Inherited Windows discovery variables such as SystemRoot and APPDATA are OS inputs.

| Variable | Purpose / component | Requirement | Default | Accepted values / validation | Security | Existing docs | Source |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `GEMINI_API_KEY` | Gemini chat credential | Selected route only | `None` | `SecretStr \| None`   | Keep local and redact. | Template and README | [neon/core/config.py:114](../neon/core/config.py#L114) · Settings.GEMINI_API_KEY |
| `GEMINI_MODEL` | Gemini model selection | Selected route only | `None` | `str \| None`  Gemini model ID with optional models/ prefix. | Standard validation. | Template and README | [neon/core/config.py:115](../neon/core/config.py#L115) · Settings.GEMINI_MODEL |
| `GROQ_API_KEY` | Groq chat and transcription credential | Selected route only | `None` | `SecretStr \| None`   | Keep local and redact. | Template and README | [neon/core/config.py:116](../neon/core/config.py#L116) · Settings.GROQ_API_KEY |
| `GROQ_MODEL` | Groq chat model | Selected route only | `None` | `str \| None`  Explicit model syntax and route eligibility. | Standard validation. | Template and README | [neon/core/config.py:117](../neon/core/config.py#L117) · Settings.GROQ_MODEL |
| `OPENROUTER_API_KEY` | OpenRouter chat credential | Selected route only | `None` | `SecretStr \| None`   | Keep local and redact. | Template and README | [neon/core/config.py:119](../neon/core/config.py#L119) · Settings.OPENROUTER_API_KEY |
| `OPENROUTER_MODEL` | OpenRouter chat model | Selected route only | `None` | `str \| None`  Eligible route requires an explicit supported :free model. | Standard validation. | Template and README | [neon/core/config.py:120](../neon/core/config.py#L120) · Settings.OPENROUTER_MODEL |
| `LLM_PROVIDER` | Startup chat provider | Optional | `'gemini'` | `str`  Trimmed lowercase identifier; startup needs an eligible Gemini, Groq or OpenRouter route. | Standard validation. | Template and README | [neon/core/config.py:135](../neon/core/config.py#L135) · Settings.LLM_PROVIDER |
| `LLM_FALLBACK_ENABLED` | Enable provider fallback | Optional | `False` | `bool`   | Standard validation. | Template and README | [neon/core/config.py:136](../neon/core/config.py#L136) · Settings.LLM_FALLBACK_ENABLED |
| `LLM_FALLBACK_ORDER` | Provider candidate order | Optional | `('gemini', 'groq', 'openrouter')` | `tuple[str, ...]`  Unique comma-separated identifiers. | Standard validation. | Template and README | [neon/core/config.py:137](../neon/core/config.py#L137) · Settings.LLM_FALLBACK_ORDER |
| `LLM_ALLOW_PAID_MODELS` | Paid models, disabled by validation | Optional | `False` | `bool`  True is rejected. | Standard validation. | Template and README | [neon/core/config.py:143](../neon/core/config.py#L143) · Settings.LLM_ALLOW_PAID_MODELS |
| `LLM_QUOTA_PROFILES` | Account/model rate and context profiles | Optional | `{}` | `dict[ProfileKey, QuotaProfile]`  JSON map of permitted provider/model keys to QuotaProfile. | Use verified account limits. | Template and README | [neon/core/config.py:138](../neon/core/config.py#L138) · Settings.LLM_QUOTA_PROFILES |
| `LLM_QUOTA_DB` | Local quota ledger path | Optional | `ENV_FILE.parent / 'data' / 'provider-quota.sqlite3'` | `Path`   | Local retention and access matter. | Absent from template | [neon/core/config.py:142](../neon/core/config.py#L142) · Settings.LLM_QUOTA_DB |
| `LLM_GEMINI_PROJECT_QUOTA` | Gemini shared-project quota | Optional | `None` | `Json[ProjectQuota] \| ProjectQuota \| None`  JSON with optional positive rpm, tpm and rpd. | Use verified account limits. | Template comment and README | [neon/core/config.py:139](../neon/core/config.py#L139) · Settings.LLM_GEMINI_PROJECT_QUOTA |
| `LLM_QUOTA_HEADROOM` | Reserved quota fraction | Optional | `0.1` | `float` gt 0, lt 1  | Use verified account limits. | Template and README | [neon/core/config.py:140](../neon/core/config.py#L140) · Settings.LLM_QUOTA_HEADROOM |
| `LLM_SIMPLE_TIMEOUT_FLOOR_SECONDS` | Simple request timeout floor in seconds | Optional | `10` | `float` ge 0.1, le 120  | Standard validation. | Template | [neon/core/config.py:141](../neon/core/config.py#L141) · Settings.LLM_SIMPLE_TIMEOUT_FLOOR_SECONDS |
| `LLM_ATTEMPT_TIMEOUT_SECONDS` | Attempt timeout in seconds | Optional | `20` | `float` ge 0.1, le 120  | Standard validation. | Template and README | [neon/core/config.py:144](../neon/core/config.py#L144) · Settings.LLM_ATTEMPT_TIMEOUT_SECONDS |
| `LLM_CONNECT_TIMEOUT_SECONDS` | Connection timeout in seconds | Optional | `5` | `float` ge 0.1, le 30  | Standard validation. | Template and README | [neon/core/config.py:145](../neon/core/config.py#L145) · Settings.LLM_CONNECT_TIMEOUT_SECONDS |
| `LLM_REQUEST_DEADLINE_SECONDS` | Request deadline in seconds | Optional | `30` | `float` ge 0.1, le 180  | Standard validation. | Template and README | [neon/core/config.py:146](../neon/core/config.py#L146) · Settings.LLM_REQUEST_DEADLINE_SECONDS |
| `LLM_MAX_RETRIES` | Maximum retries override | Optional | `None` | `int \| None` ge 0, le 3  | Standard validation. | Template comment and README | [neon/core/config.py:147](../neon/core/config.py#L147) · Settings.LLM_MAX_RETRIES |
| `LLM_RETRY_BACKOFF_SECONDS` | Retry backoff in seconds | Optional | `0.5` | `float` ge 0.01, le 5  | Standard validation. | Template and README | [neon/core/config.py:148](../neon/core/config.py#L148) · Settings.LLM_RETRY_BACKOFF_SECONDS |
| `LLM_MAX_RETRY_AFTER_SECONDS` | Maximum Retry-After wait in seconds | Optional | `1` | `float` ge 0, le 10  | Standard validation. | Template and README | [neon/core/config.py:149](../neon/core/config.py#L149) · Settings.LLM_MAX_RETRY_AFTER_SECONDS |
| `GROQ_FREE_TIER_CONFIRMED` | Assert verified Groq Free plan | Optional | `False` | `bool`   | Use verified account limits. | Template and README | [neon/core/config.py:118](../neon/core/config.py#L118) · Settings.GROQ_FREE_TIER_CONFIRMED |
| `LOG_LEVEL` | Logging severity | Optional | `'INFO'` | `Literal['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL']`   | Standard validation. | Template and README | [neon/core/config.py:150](../neon/core/config.py#L150) · Settings.LOG_LEVEL |
| `OPENROUTER_MODEL_FALLBACK_ENABLED` | Enable alternate OpenRouter models | Optional | `False` | `bool`   | Standard validation. | Template and README | [neon/core/config.py:121](../neon/core/config.py#L121) · Settings.OPENROUTER_MODEL_FALLBACK_ENABLED |
| `OPENROUTER_MODEL_FALLBACK_ORDER` | Order alternate OpenRouter models | Optional | `()` | `tuple[str, ...]`  Up to two distinct explicit vendor/model:free IDs. | Standard validation. | Template and README | [neon/core/config.py:122](../neon/core/config.py#L122) · Settings.OPENROUTER_MODEL_FALLBACK_ORDER |
| `NEON_RESPONSE_STYLE` | Chat response detail | Optional | `'concise'` | `Literal['concise', 'detailed']`   | Standard validation. | Template and README | [neon/core/config.py:123](../neon/core/config.py#L123) · Settings.NEON_RESPONSE_STYLE |
| `NEON_INTENT_ROUTING_MODE` | Local intent routing policy | Optional | `'observe'` | `Literal['off', 'observe', 'active']`   | Standard validation. | Template and README | [neon/core/config.py:124](../neon/core/config.py#L124) · Settings.NEON_INTENT_ROUTING_MODE |
| `NEON_INTENT_MODEL_DIR` | Pinned intent asset directory | Optional | `None` | `Path \| None`   | Standard validation. | Template comment and README | [neon/core/config.py:125](../neon/core/config.py#L125) · Settings.NEON_INTENT_MODEL_DIR |
| `NEON_CONTEXT_MAX_TURNS` | Context turn limit | Optional | `12` | `int` ge 0, le 100  | Standard validation. | Template and README | [neon/core/config.py:126](../neon/core/config.py#L126) · Settings.NEON_CONTEXT_MAX_TURNS |
| `NEON_CONTEXT_HISTORY_BYTES` | Soft history byte budget | Optional | `3072` | `int` ge 0, le 1048576  | Standard validation. | Template and README | [neon/core/config.py:127](../neon/core/config.py#L127) · Settings.NEON_CONTEXT_HISTORY_BYTES |
| `NEON_CONTEXT_RECENT_TURNS` | Recent turns retained preferentially | Optional | `3` | `int` ge 1, le 100  | Standard validation. | Template and README | [neon/core/config.py:128](../neon/core/config.py#L128) · Settings.NEON_CONTEXT_RECENT_TURNS |
| `NEON_COMPACT_TOOL_RESULTS` | Compact eligible tool results | Optional | `True` | `bool`   | Standard validation. | Template and README | [neon/core/config.py:129](../neon/core/config.py#L129) · Settings.NEON_COMPACT_TOOL_RESULTS |
| `NEON_VOICE_ENABLED` | Initial microphone diagnostics state | Optional | `False` | `bool`   | Standard validation. | Template and README | [neon/core/config.py:159](../neon/core/config.py#L159) · Settings.NEON_VOICE_ENABLED |
| `NEON_MIC_DEVICE` | Microphone device | Optional | `'default'` | `Literal['default'] \| int`  default or nonnegative index. | Standard validation. | Template and README | [neon/core/config.py:171](../neon/core/config.py#L171) · Settings.NEON_MIC_DEVICE |
| `NEON_AUDIO_SAMPLE_RATE` | Sample rate in Hz | Optional | `16000` | `int` ge 8000, le 48000  | Standard validation. | Template and README | [neon/core/config.py:172](../neon/core/config.py#L172) · Settings.NEON_AUDIO_SAMPLE_RATE |
| `NEON_WAKE_THRESHOLD` | Wake confidence threshold | Optional | `WAKE_THRESHOLD_DEFAULT` | `float` ge WAKE_THRESHOLD_MIN, le WAKE_THRESHOLD_MAX  | Standard validation. | Template and README | [neon/core/config.py:173](../neon/core/config.py#L173) · Settings.NEON_WAKE_THRESHOLD |
| `NEON_AUDIO_RECORD_SECONDS` | Default recording length in seconds | Optional | `5` | `float` ge 0.1, le 60 Cannot exceed maximum recording length. | Standard validation. | Template and README | [neon/core/config.py:174](../neon/core/config.py#L174) · Settings.NEON_AUDIO_RECORD_SECONDS |
| `NEON_AUDIO_MAX_RECORD_SECONDS` | Maximum recording length in seconds | Optional | `30` | `float` ge 0.1, le 60  | Standard validation. | Template and README | [neon/core/config.py:175](../neon/core/config.py#L175) · Settings.NEON_AUDIO_MAX_RECORD_SECONDS |
| `NEON_VAD_ENABLED` | Enable speech-ended capture | Optional | `True` | `bool`   | Standard validation. | Template and README | [neon/core/config.py:176](../neon/core/config.py#L176) · Settings.NEON_VAD_ENABLED |
| `NEON_VAD_START_TIMEOUT_SECONDS` | Seconds waiting for start of speech | Optional | `5` | `float` ge 0.5, le 15  | Standard validation. | Template and README | [neon/core/config.py:177](../neon/core/config.py#L177) · Settings.NEON_VAD_START_TIMEOUT_SECONDS |
| `NEON_VAD_TRAILING_MS` | Trailing silence in ms | Optional | `700` | `int` ge 200, le 2500  | Standard validation. | Template and README | [neon/core/config.py:178](../neon/core/config.py#L178) · Settings.NEON_VAD_TRAILING_MS |
| `NEON_VAD_PREROLL_MS` | Pre-roll in ms | Optional | `300` | `int` ge 0, le 1000  | Standard validation. | Template and README | [neon/core/config.py:179](../neon/core/config.py#L179) · Settings.NEON_VAD_PREROLL_MS |
| `NEON_VAD_MIN_SPEECH_MS` | Minimum speech in ms | Optional | `250` | `int` ge 60, le 2000  | Standard validation. | Template and README | [neon/core/config.py:180](../neon/core/config.py#L180) · Settings.NEON_VAD_MIN_SPEECH_MS |
| `NEON_VAD_MAX_SECONDS` | VAD duration ceiling in seconds | Optional | `30` | `float` ge 1, le 60  | Standard validation. | Template and README | [neon/core/config.py:181](../neon/core/config.py#L181) · Settings.NEON_VAD_MAX_SECONDS |
| `NEON_STT_PROVIDER` | Transcription provider | Optional | `'groq'` | `Literal['groq']`   | Standard validation. | Template and README | [neon/core/config.py:182](../neon/core/config.py#L182) · Settings.NEON_STT_PROVIDER |
| `NEON_STT_MODEL` | Transcription model | Optional | `'whisper-large-v3-turbo'` | `Literal['whisper-large-v3-turbo', 'whisper-large-v3']`   | Standard validation. | Template and README | [neon/core/config.py:183](../neon/core/config.py#L183) · Settings.NEON_STT_MODEL |
| `NEON_STT_LANGUAGE` | Transcription language mode | Optional | `'auto'` | `STTLanguage`   | Standard validation. | Template and README | [neon/core/config.py:184](../neon/core/config.py#L184) · Settings.NEON_STT_LANGUAGE |
| `NEON_STT_TIMEOUT_SECONDS` | Transcription timeout in seconds | Optional | `20` | `float` ge 1, le 60  | Standard validation. | Template and README | [neon/core/config.py:185](../neon/core/config.py#L185) · Settings.NEON_STT_TIMEOUT_SECONDS |
| `NEON_STT_CLOUD_ENABLED` | Permit cloud STT consent | Optional | `False` | `bool`   | Requires explicit authorization. | Template and README | [neon/core/config.py:186](../neon/core/config.py#L186) · Settings.NEON_STT_CLOUD_ENABLED |
| `NEON_TTS_ENABLED` | Enable speech synthesis | Optional | `False` | `bool`   | Standard validation. | Template and README | [neon/core/config.py:187](../neon/core/config.py#L187) · Settings.NEON_TTS_ENABLED |
| `NEON_TTS_PROVIDER` | Speech synthesis provider | Optional | `'edge'` | `TTSProviderName`   | Standard validation. | Template and README | [neon/core/config.py:188](../neon/core/config.py#L188) · Settings.NEON_TTS_PROVIDER |
| `NEON_TTS_CLOUD_ENABLED` | Permit Edge cloud consent | Optional | `False` | `bool`   | Requires explicit authorization. | Template and README | [neon/core/config.py:189](../neon/core/config.py#L189) · Settings.NEON_TTS_CLOUD_ENABLED |
| `NEON_TTS_LANGUAGE` | Speech language | Optional | `'auto'` | `TTSLanguage`   | Standard validation. | Template and README | [neon/core/config.py:190](../neon/core/config.py#L190) · Settings.NEON_TTS_LANGUAGE |
| `NEON_TTS_VOICE` | Explicit or automatic speech voice | Optional | `'auto'` | `TTSVoice`   | Standard validation. | Template and README | [neon/core/config.py:191](../neon/core/config.py#L191) · Settings.NEON_TTS_VOICE |
| `NEON_TTS_RATE` | Speech rate adjustment | Optional | `0` | `TTSRate`   | Standard validation. | Template and README | [neon/core/config.py:195](../neon/core/config.py#L195) · Settings.NEON_TTS_RATE |
| `NEON_TTS_VOLUME` | Speech volume percentage | Optional | `100` | `TTSVolume`   | Standard validation. | Template and README | [neon/core/config.py:196](../neon/core/config.py#L196) · Settings.NEON_TTS_VOLUME |
| `NEON_TTS_PITCH` | Edge pitch adjustment | Optional | `0` | `TTSPitch`   | Standard validation. | Template and README | [neon/core/config.py:197](../neon/core/config.py#L197) · Settings.NEON_TTS_PITCH |
| `NEON_TTS_VOICE_EN` | Speech timeout in seconds | Optional | `'en-GB-SoniaNeural'` | `TTSVoice`   | Standard validation. | Template and README | [neon/core/config.py:192](../neon/core/config.py#L192) · Settings.NEON_TTS_VOICE_EN |
| `NEON_TTS_VOICE_HI` | Automatic English voice | Optional | `'hi-IN-SwaraNeural'` | `TTSVoice`   | Standard validation. | Template and README | [neon/core/config.py:193](../neon/core/config.py#L193) · Settings.NEON_TTS_VOICE_HI |
| `NEON_TTS_VOICE_HINGLISH` | Automatic Hindi voice | Optional | `'hi-IN-SwaraNeural'` | `TTSVoice`   | Standard validation. | Template and README | [neon/core/config.py:194](../neon/core/config.py#L194) · Settings.NEON_TTS_VOICE_HINGLISH |
| `NEON_TTS_TIMEOUT_SECONDS` | Automatic Hinglish voice | Optional | `20` | `TTSTimeout`   | Standard validation. | Template and README | [neon/core/config.py:198](../neon/core/config.py#L198) · Settings.NEON_TTS_TIMEOUT_SECONDS |
| `NEON_TTS_OFFLINE_FALLBACK_ENABLED` | Enable eligible SAPI fallback | Optional | `False` | `bool`   | Standard validation. | Template and README | [neon/core/config.py:199](../neon/core/config.py#L199) · Settings.NEON_TTS_OFFLINE_FALLBACK_ENABLED |
| `NEON_TTS_STREAMING_ENABLED` | Enable streaming synthesis | Optional | `True` | `bool`   | Standard validation. | Template and README | [neon/core/config.py:200](../neon/core/config.py#L200) · Settings.NEON_TTS_STREAMING_ENABLED |
| `NEON_TTS_PREBUFFER_MS` | Playback prebuffer in ms | Optional | `120` | `int` ge 50, le 1000  | Standard validation. | Template and README | [neon/core/config.py:201](../neon/core/config.py#L201) · Settings.NEON_TTS_PREBUFFER_MS |
| `NEON_VOICE_REPLY_ENABLED` | Enable spoken answers | Optional | `True` | `bool`   | Standard validation. | Template and README | [neon/core/config.py:160](../neon/core/config.py#L160) · Settings.NEON_VOICE_REPLY_ENABLED |
| `NEON_VOICE_FOLLOWUP_SECONDS` | Follow-up window in seconds | Optional | `10` | `float` ge 0.5, le 60  | Standard validation. | Template and README | [neon/core/config.py:161](../neon/core/config.py#L161) · Settings.NEON_VOICE_FOLLOWUP_SECONDS |
| `NEON_VOICE_SPOKEN_MAX_CHARS` | Spoken reply length limit | Optional | `MAX_TTS_TEXT_CHARS` | `int` ge 80, le MAX_TTS_TEXT_CHARS  | Standard validation. | Template and README | [neon/core/config.py:162](../neon/core/config.py#L162) · Settings.NEON_VOICE_SPOKEN_MAX_CHARS |
| `NEON_VOICE_PIPELINE_DIAGNOSTICS` | Voice pipeline diagnostics | Optional | `True` | `bool`   | Standard validation. | Template and README | [neon/core/config.py:163](../neon/core/config.py#L163) · Settings.NEON_VOICE_PIPELINE_DIAGNOSTICS |
| `NEON_VOICE_PERF_ENABLED` | Voice timing diagnostics | Optional | `True` | `bool`   | Standard validation. | Template and README | [neon/core/config.py:164](../neon/core/config.py#L164) · Settings.NEON_VOICE_PERF_ENABLED |
| `NEON_VOICE_PERF_HISTORY_SIZE` | Number of stored in-session timings | Optional | `50` | `int` ge 1, le 50  | Standard validation. | Template and README | [neon/core/config.py:165](../neon/core/config.py#L165) · Settings.NEON_VOICE_PERF_HISTORY_SIZE |
| `NEON_STT_HINTS_ENABLED` | Allow STT hints | Optional | `False` | `bool`   | Standard validation. | Template and README | [neon/core/config.py:166](../neon/core/config.py#L166) · Settings.NEON_STT_HINTS_ENABLED |
| `NEON_VOICE_CONCISE_REPLIES` | Request concise voice replies | Optional | `True` | `bool`   | Standard validation. | Template and README | [neon/core/config.py:167](../neon/core/config.py#L167) · Settings.NEON_VOICE_CONCISE_REPLIES |
| `NEON_VOICE_AI_ATTEMPT_SECONDS` | Voice AI attempt seconds | Optional | `10` | `float` ge 1, le 30  | Standard validation. | Template and README | [neon/core/config.py:168](../neon/core/config.py#L168) · Settings.NEON_VOICE_AI_ATTEMPT_SECONDS |
| `NEON_VOICE_AI_BUDGET_SECONDS` | Voice AI budget seconds | Optional | `18` | `float` ge 1, le 90  | Standard validation. | Template and README | [neon/core/config.py:169](../neon/core/config.py#L169) · Settings.NEON_VOICE_AI_BUDGET_SECONDS |
| `NEON_VOICE_AI_MAX_RETRIES` | Voice AI retries | Optional | `1` | `int` ge 0, le 1  | Standard validation. | Template and README | [neon/core/config.py:170](../neon/core/config.py#L170) · Settings.NEON_VOICE_AI_MAX_RETRIES |
| `NEON_CONFIRM_ALL_APP_LAUNCHES` | Require all app launches to be confirmed | Optional | `False` | `bool`   | Standard validation. | Template and README | [neon/core/config.py:130](../neon/core/config.py#L130) · Settings.NEON_CONFIRM_ALL_APP_LAUNCHES |
| `NEON_MIN_BRIGHTNESS` | Minimum brightness percent | Optional | `10` | `int` ge 1, le 100  | Standard validation. | Template and README | [neon/core/config.py:131](../neon/core/config.py#L131) · Settings.NEON_MIN_BRIGHTNESS |
| `NEON_FILE_SEARCH_MAX_ENTRIES` | Search scan entry budget | Optional | `4000` | `int` ge 50, le 20000  | Standard validation. | Template and README | [neon/core/config.py:132](../neon/core/config.py#L132) · Settings.NEON_FILE_SEARCH_MAX_ENTRIES |
| `NEON_FILE_SEARCH_SECONDS` | Search scan duration in seconds | Optional | `1.5` | `float` ge 0.1, le 5  | Standard validation. | Template and README | [neon/core/config.py:133](../neon/core/config.py#L133) · Settings.NEON_FILE_SEARCH_SECONDS |
| `NEON_SCREENSHOT_DIRECTORY` | Local screenshot directory | Optional | `None` | `Path \| None`   | Local retention and access matter. | Absent from template and README | [neon/core/config.py:134](../neon/core/config.py#L134) · Settings.NEON_SCREENSHOT_DIRECTORY |

## Registered tool inventory

Schemas show provider-visible names, required fields, alternatives, defaults and bounds. Additional local validators can narrow accepted values. Argument descriptions come from the snapshot. Proposed prompts are unverified as end-to-end aliases. All registrations in this release are enabled in the baseline. Host probes, provider support and turn context can narrow what is available. Test links identify exact tool-name references in test functions and do not imply live behavior or comprehensive branch coverage.

### 01. Get local time · `get_local_time`

**Category and capabilities.** system / monitoring. system.

**Purpose and successful result.** Get the current date and time from the host Windows clock.

**Implementation.** [neon/tools/builtin.py:60](../neon/tools/builtin.py#L60) · create_tool_registry.<locals>.get_local_time · [tests/tool_inventory.json:102](../tests/tool_inventory.json#L102).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| None | — | — | Empty object |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag false. Static permission policy. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Local clock, psutil and Windows data sources. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Readings are host snapshots. Some sensors and battery details can be null or unsupported. Local observation; results can contain private metadata.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_localized_voice_readings.py:55](../tests/test_localized_voice_readings.py#L55) · test_direct_readings_localize_all_languages_without_model_continuation; [tests/test_localized_voice_readings.py:86](../tests/test_localized_voice_readings.py#L86) · test_continuous_tools_switch_english_hinglish_hindi_english; [tests/test_localized_voice_readings.py:141](../tests/test_localized_voice_readings.py#L141) · test_unrelated_voice_tool_call_cannot_read_local_clock; [tests/test_reading_freshness.py:74](../tests/test_reading_freshness.py#L74) · test_history_is_labeled_and_does_not_sample_or_call_a_provider. Coverage signals inferred from test names: Voice, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize missing sensors, no battery, partial process readings.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “What time is it?”

**Additional proposed prompts.** English “Show the local time.” · Hinglish “Abhi local time kya hai?” · Hindi “अभी स्थानीय समय क्या है?” · invalid or ambiguous “Set the clock back an hour.”

### 02. Get battery status · `get_battery_status`

**Category and capabilities.** system / monitoring. system.

**Purpose and successful result.** Read the host battery percentage, active charging, and AC connection status. Null readings indicate unavailable information.

**Implementation.** [neon/tools/builtin.py:67](../neon/tools/builtin.py#L67) · create_tool_registry.<locals>.get_battery_status · [tests/tool_inventory.json:126](../tests/tool_inventory.json#L126).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| None | — | — | Empty object |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag false. Static permission policy. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Local clock, psutil and Windows data sources. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Readings are host snapshots. Some sensors and battery details can be null or unsupported. Local observation; results can contain private metadata.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_chat_providers.py:153](../tests/test_chat_providers.py#L153) · test_groq_typed_turn_limits_only_unambiguous_payloads; [tests/test_intent_router.py:61](../tests/test_intent_router.py#L61) · test_observation_compares_candidate_against_registered_results; [tests/test_localized_voice_readings.py:55](../tests/test_localized_voice_readings.py#L55) · test_direct_readings_localize_all_languages_without_model_continuation; [tests/test_localized_voice_readings.py:76](../tests/test_localized_voice_readings.py#L76) · test_recovered_reading_localizes_heading_and_verified_values. Coverage signals inferred from test names: Success, Ambiguity, Failure, Voice, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize missing sensors, no battery, partial process readings.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “How much battery is left?”

**Additional proposed prompts.** English “Show battery percentage and charging status.” · Hinglish “Battery kitni bachi hai?” · Hindi “बैटरी कितनी बची है?” · invalid or ambiguous “Charge the battery now.”

### 03. Get memory usage · `get_memory_usage`

**Category and capabilities.** system / monitoring. system.

**Purpose and successful result.** Read total, used, and available physical RAM in bytes and RAM usage percentage.

**Implementation.** [neon/tools/builtin.py:86](../neon/tools/builtin.py#L86) · create_tool_registry.<locals>.get_memory_usage · [tests/tool_inventory.json:150](../tests/tool_inventory.json#L150).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| None | — | — | Empty object |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag false. Static permission policy. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Local clock, psutil and Windows data sources. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Readings are host snapshots. Some sensors and battery details can be null or unsupported. Local observation; results can contain private metadata.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_chat_providers.py:153](../tests/test_chat_providers.py#L153) · test_groq_typed_turn_limits_only_unambiguous_payloads; [tests/test_localized_voice_readings.py:55](../tests/test_localized_voice_readings.py#L55) · test_direct_readings_localize_all_languages_without_model_continuation; [tests/test_localized_voice_readings.py:86](../tests/test_localized_voice_readings.py#L86) · test_continuous_tools_switch_english_hinglish_hindi_english; [tests/test_phase1_hardening.py:220](../tests/test_phase1_hardening.py#L220) · test_numeric_display_preserves_units_and_unavailable_values. Coverage signals inferred from test names: Ambiguity, Failure, Voice, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize missing sensors, no battery, partial process readings.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “How much RAM is in use?”

**Additional proposed prompts.** English “Show available physical memory.” · Hinglish “Kitni RAM use ho rahi hai?” · Hindi “कितनी रैम इस्तेमाल हो रही है?” · invalid or ambiguous “Install more RAM.”

### 04. Get cpu usage · `get_cpu_usage`

**Category and capabilities.** system / monitoring. system.

**Purpose and successful result.** Read system-wide CPU utilization, logical and physical core counts, and processor architecture.

**Implementation.** [neon/tools/builtin.py:99](../neon/tools/builtin.py#L99) · create_tool_registry.<locals>.get_cpu_usage · [tests/tool_inventory.json:174](../tests/tool_inventory.json#L174).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| None | — | — | Empty object |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag false. Static permission policy. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Local clock, psutil and Windows data sources. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Readings are host snapshots. Some sensors and battery details can be null or unsupported. Local observation; results can contain private metadata.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_monitoring.py:162](../tests/test_monitoring.py#L162) · test_multilingual_monitoring_uses_existing_read_only_tool_batch; [tests/test_localized_voice_readings.py:55](../tests/test_localized_voice_readings.py#L55) · test_direct_readings_localize_all_languages_without_model_continuation; [tests/test_localized_voice_readings.py:86](../tests/test_localized_voice_readings.py#L86) · test_continuous_tools_switch_english_hinglish_hindi_english; [tests/test_multi_provider.py:225](../tests/test_multi_provider.py#L225) · test_cli_commands_are_deterministic. Coverage signals inferred from test names: Failure, Repeat, Voice. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize missing sensors, no battery, partial process readings.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Show current CPU utilization.”

**Additional proposed prompts.** English “Show the system-wide CPU load.” · Hinglish “Abhi CPU load dikhao.” · Hindi “अभी सीपीयू का उपयोग दिखाओ।” · invalid or ambiguous “Speed up the processor.”

### 05. Get disk usage · `get_disk_usage`

**Category and capabilities.** system / monitoring. system.

**Purpose and successful result.** Read total, used, and free bytes by local Windows drive letter.

**Implementation.** [neon/tools/monitoring.py:42](../neon/tools/monitoring.py#L42) · get_disk_usage · [tests/tool_inventory.json:198](../tests/tool_inventory.json#L198).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `drive` | Optional | `{"anyOf": [{"pattern": "^[A-Za-z]:?$", "type": "string"}, {"type": "null"}], "default": null}` | A local Windows drive letter, such as C or C:. Omit to list local drives. |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag false. Static permission policy. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Local clock, psutil and Windows data sources. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Readings are host snapshots. Some sensors and battery details can be null or unsupported. Local observation; results can contain private metadata.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_monitoring.py:25](../tests/test_monitoring.py#L25) · test_disk_reads_only_requested_local_drive_and_rejects_paths; [tests/test_monitoring.py:162](../tests/test_monitoring.py#L162) · test_multilingual_monitoring_uses_existing_read_only_tool_batch. Coverage signals inferred from test names: Success, Invalid, Denial. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize missing sensors, no battery, partial process readings.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “How much space is free on C drive?”

**Additional proposed prompts.** English “Show storage usage on the C drive.” · Hinglish “C drive mein kitni free space hai?” · Hindi “सी ड्राइव में कितनी जगह खाली है?” · invalid or ambiguous “Show disk usage for an unspecified drive among several drives.”

### 06. Get system uptime · `get_system_uptime`

**Category and capabilities.** system / monitoring. system.

**Purpose and successful result.** Read elapsed seconds since the local operating system booted.

**Implementation.** [neon/tools/monitoring.py:70](../neon/tools/monitoring.py#L70) · get_system_uptime · [tests/tool_inventory.json:237](../tests/tool_inventory.json#L237).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| None | — | — | Empty object |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag false. Static permission policy. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Local clock, psutil and Windows data sources. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Readings are host snapshots. Some sensors and battery details can be null or unsupported. Local observation; results can contain private metadata.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_monitoring.py:44](../tests/test_monitoring.py#L44) · test_uptime_unavailable_or_fresh; [tests/test_monitoring.py:162](../tests/test_monitoring.py#L162) · test_multilingual_monitoring_uses_existing_read_only_tool_batch. Coverage signals inferred from test names: Failure. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize missing sensors, no battery, partial process readings.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “How long has Windows been running?”

**Additional proposed prompts.** English “Show time since the last boot.” · Hinglish “Windows kitni der se chal raha hai?” · Hindi “विंडोज़ कितनी देर से चल रहा है?” · invalid or ambiguous “Reset the operating-system uptime.”

### 07. List process usage · `list_process_usage`

**Category and capabilities.** system / monitoring. system.

**Purpose and successful result.** Rank sampled running processes by resident memory or recent CPU usage. Results may be partial.

**Implementation.** [neon/tools/monitoring.py:83](../neon/tools/monitoring.py#L83) · list_process_usage · [tests/tool_inventory.json:261](../tests/tool_inventory.json#L261).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `limit` | Optional | `{"default": 5, "maximum": 10, "minimum": 1, "type": "integer"}` |  |
| `sort_by` | Optional | `{"default": "memory", "enum": ["memory", "cpu"], "type": "string"}` |  |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag false. Static permission policy. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Local clock, psutil and Windows data sources. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Readings are host snapshots. Some sensors and battery details can be null or unsupported. Local observation; results can contain private metadata.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_monitoring.py:60](../tests/test_monitoring.py#L60) · test_process_scan_is_bounded_and_handles_denied_or_exited_processes; [tests/test_monitoring.py:78](../tests/test_monitoring.py#L78) · test_cpu_process_ranking_uses_one_short_sample_and_checks_identity. Coverage signals inferred from test names: Denial. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize missing sensors, no battery, partial process readings.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Show processes using the most RAM.”

**Additional proposed prompts.** English “List the top processes by memory use.” · Hinglish “RAM sabse zyada use karne wale processes dikhao.” · Hindi “सबसे ज़्यादा रैम इस्तेमाल करने वाली प्रक्रियाएँ दिखाओ।” · invalid or ambiguous “Kill the busiest process.”

### 08. Get network status · `get_network_status`

**Category and capabilities.** system / monitoring. system.

**Purpose and successful result.** Read local interface link status, reported speed, and cumulative traffic. Internet reachability is not tested.

**Implementation.** [neon/tools/monitoring.py:137](../neon/tools/monitoring.py#L137) · get_network_status · [tests/tool_inventory.json:302](../tests/tool_inventory.json#L302).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| None | — | — | Empty object |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag false. Static permission policy. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Local clock, psutil and Windows data sources. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Readings are host snapshots. Some sensors and battery details can be null or unsupported. Local observation; results can contain private metadata.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_monitoring.py:96](../tests/test_monitoring.py#L96) · test_network_reports_link_and_counters_without_identifiers. Coverage signals inferred from test names: none found. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize missing sensors, no battery, partial process readings.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Show my local network adapters.”

**Additional proposed prompts.** English “Which local interfaces report an active link?” · Hinglish “Local network adapters ka status dikhao.” · Hindi “स्थानीय नेटवर्क अडैप्टर की स्थिति दिखाओ।” · invalid or ambiguous “Check internet reachability through every network.”

### 09. Get hardware temperatures · `get_hardware_temperatures`

**Category and capabilities.** system / monitoring. system.

**Purpose and successful result.** Read the highest available CPU or GPU sensor temperature in Celsius. Unsupported sensors are reported.

**Implementation.** [neon/tools/monitoring.py:178](../neon/tools/monitoring.py#L178) · get_hardware_temperatures · [tests/tool_inventory.json:326](../tests/tool_inventory.json#L326).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `component` | Optional | `{"default": "both", "enum": ["cpu", "gpu", "both"], "type": "string"}` |  |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag false. Static permission policy. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Local clock, psutil and Windows data sources. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Readings are host snapshots. Some sensors and battery details can be null or unsupported. Local observation; results can contain private metadata.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_monitoring.py:113](../tests/test_monitoring.py#L113) · test_temperature_uses_only_identified_sensors_and_reports_partial_availability; [tests/test_monitoring.py:125](../tests/test_monitoring.py#L125) · test_windows_nvidia_temperature_releases_driver_and_skips_failed_devices; [tests/test_monitoring.py:162](../tests/test_monitoring.py#L162) · test_multilingual_monitoring_uses_existing_read_only_tool_batch. Coverage signals inferred from test names: Failure. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize missing sensors, no battery, partial process readings.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “What CPU temperature can Windows read?”

**Additional proposed prompts.** English “Show the available hardware temperature readings.” · Hinglish “CPU ka available temperature dikhao.” · Hindi “उपलब्ध सीपीयू तापमान दिखाओ।” · invalid or ambiguous “Make the CPU cooler.”

### 10. Lock workstation · `lock_workstation`

**Category and capabilities.** power / power / diagnostics. system.

**Purpose and successful result.** Request locking the current Windows workstation.

**Implementation.** [neon/desktop/power.py:181](../neon/desktop/power.py#L181) · lock_workstation · [tests/tool_inventory.json:361](../tests/tool_inventory.json#L361).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| None | — | — | Empty object |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/power.py:83](../neon/desktop/power.py#L83) · lock_permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Windows power APIs and fixed read-only diagnostic. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Disruptive actions need review where protected. OS policy and hardware can refuse a power change. Terminal scope is fixed. May change local state or save an artifact as described above.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_power_terminal.py:120](../tests/test_power_terminal.py#L120) · test_native_power_checks_availability_and_uses_no_force_flags. Coverage signals inferred from test names: none found. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize mock shutdown/restart, reject closeout, unsupported power state, fixed diagnostics.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Lock this workstation.”

**Additional proposed prompts.** English “Lock my Windows session now.” · Hinglish “Workstation lock karo.” · Hindi “वर्कस्टेशन लॉक करो।” · invalid or ambiguous “Lock the other user's session.”

### 11. Request power action · `request_power_action`

**Category and capabilities.** power / power / diagnostics. system.

**Purpose and successful result.** Request sleep, hibernate, shutdown, restart or sign-out with typed confirmation.

**Implementation.** [neon/desktop/power.py:186](../neon/desktop/power.py#L186) · request_power_action · [tests/tool_inventory.json:385](../tests/tool_inventory.json#L385).

**Registered parameters.** Required fields are `operation`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `operation` | Required | `{"enum": ["sleep", "hibernate", "shutdown", "restart", "sign_out"], "type": "string"}` |  |

Additional properties `false`.

**Permission and authorization.** `confirm`. Request-evidence flag true. [neon/desktop/power.py:87](../neon/desktop/power.py#L87) · action_permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Windows power APIs and fixed read-only diagnostic. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Disruptive actions need review where protected. OS policy and hardware can refuse a power change. Terminal scope is fixed. May change local state or save an artifact as described above.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_power_terminal.py:50](../tests/test_power_terminal.py#L50) · test_power_operations_defer_voice_and_require_fresh_typed_approval; [tests/test_power_terminal.py:78](../tests/test_power_terminal.py#L78) · test_untrusted_or_mismatched_power_requests_never_dispatch; [tests/test_power_terminal.py:87](../tests/test_power_terminal.py#L87) · test_mismatched_power_action_explains_power_authorization; [tests/test_power_terminal.py:97](../tests/test_power_terminal.py#L97) · test_cancellation_after_confirmation_prevents_dispatch. Coverage signals inferred from test names: Approval, Cancellation, Voice, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize mock shutdown/restart, reject closeout, unsupported power state, fixed diagnostics.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Ask me before restarting Windows.”

**Additional proposed prompts.** English “Request Windows shutdown and ask for approval.” · Hinglish “Windows restart karne se pehle approval lo.” · Hindi “विंडोज़ रीस्टार्ट करने से पहले अनुमति लो।” · invalid or ambiguous “Restart it sometime.”

**Proposed confirmation test.** Review the displayed target and type n to decline. In a controlled fixture, repeat for the same intended target and type y at the new prompt to approve.

### 12. List power plans · `list_power_plans`

**Category and capabilities.** system / power / diagnostics. system.

**Purpose and successful result.** List the available Windows power plans.

**Implementation.** [neon/desktop/power.py:207](../neon/desktop/power.py#L207) · list_power_plans · [tests/tool_inventory.json:424](../tests/tool_inventory.json#L424).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| None | — | — | Empty object |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag false. Static permission policy. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Windows power APIs and fixed read-only diagnostic. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Disruptive actions need review where protected. OS policy and hardware can refuse a power change. Terminal scope is fixed. Local observation; results can contain private metadata.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_power_terminal.py:188](../tests/test_power_terminal.py#L188) · test_queries_parse_localized_power_plans_without_confirming. Coverage signals inferred from test names: Approval, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize mock shutdown/restart, reject closeout, unsupported power state, fixed diagnostics.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “List my Windows power plans.”

**Additional proposed prompts.** English “Show the available Windows power plans.” · Hinglish “Windows power plans dikhao.” · Hindi “विंडोज़ के पावर प्लान दिखाओ।” · invalid or ambiguous “Create a custom power plan.”

### 13. Get active power plan · `get_active_power_plan`

**Category and capabilities.** system / power / diagnostics. system.

**Purpose and successful result.** Read the active Windows power plan.

**Implementation.** [neon/desktop/power.py:211](../neon/desktop/power.py#L211) · get_active_power_plan · [tests/tool_inventory.json:448](../tests/tool_inventory.json#L448).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| None | — | — | Empty object |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag false. Static permission policy. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Windows power APIs and fixed read-only diagnostic. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Disruptive actions need review where protected. OS policy and hardware can refuse a power change. Terminal scope is fixed. Local observation; results can contain private metadata.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_power_terminal.py:188](../tests/test_power_terminal.py#L188) · test_queries_parse_localized_power_plans_without_confirming. Coverage signals inferred from test names: Approval, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize mock shutdown/restart, reject closeout, unsupported power state, fixed diagnostics.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Which power plan is active?”

**Additional proposed prompts.** English “Show the current Windows power profile.” · Hinglish “Kaunsa power plan active hai?” · Hindi “कौन सा पावर प्लान सक्रिय है?” · invalid or ambiguous “Activate whichever plan is best.”

### 14. Set power plan · `set_power_plan`

**Category and capabilities.** power / power / diagnostics. system.

**Purpose and successful result.** Set and verify an available Windows power plan after typed confirmation.

**Implementation.** [neon/desktop/power.py:251](../neon/desktop/power.py#L251) · set_power_plan · [tests/tool_inventory.json:472](../tests/tool_inventory.json#L472).

**Registered parameters.** Required fields are `plan`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `plan` | Required | `{"maxLength": 80, "minLength": 1, "type": "string"}` | Exact available plan name or plan GUID named by the user. |

Additional properties `false`.

**Permission and authorization.** `confirm`. Request-evidence flag true. [neon/desktop/power.py:218](../neon/desktop/power.py#L218) · plan_permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Windows power APIs and fixed read-only diagnostic. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Disruptive actions need review where protected. OS policy and hardware can refuse a power change. Terminal scope is fixed. May change local state or save an artifact as described above.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_power_terminal.py:167](../tests/test_power_terminal.py#L167) · test_power_plan_revalidation_and_verified_completion. Coverage signals inferred from test names: Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize mock shutdown/restart, reject closeout, unsupported power state, fixed diagnostics.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Select the Balanced power plan if available.”

**Additional proposed prompts.** English “Switch to an available power plan I selected.” · Hinglish “Balanced power plan available ho to select karo.” · Hindi “उपलब्ध हो तो बैलेंस्ड पावर प्लान चुनो।” · invalid or ambiguous “Select a nonexistent plan.”

**Proposed confirmation test.** Review the displayed target and type n to decline. In a controlled fixture, repeat for the same intended target and type y at the new prompt to approve.

### 15. Run terminal diagnostic · `run_terminal_diagnostic`

**Category and capabilities.** system / power / diagnostics. system.

**Purpose and successful result.** Run the fixed read-only Windows version diagnostic.

**Implementation.** [neon/desktop/terminal.py:139](../neon/desktop/terminal.py#L139) · run_terminal_diagnostic · [tests/tool_inventory.json:507](../tests/tool_inventory.json#L507).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `operation` | Optional | `{"const": "windows_version", "default": "windows_version", "type": "string"}` |  |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag true. [neon/desktop/terminal.py:128](../neon/desktop/terminal.py#L128) · diagnostic_permission. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Windows power APIs and fixed read-only diagnostic. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Disruptive actions need review where protected. OS policy and hardware can refuse a power change. Terminal scope is fixed. Local observation; results can contain private metadata.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. UNVERIFIED individual case; see domain and shared suites. Coverage signals inferred from test names: none found. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize mock shutdown/restart, reject closeout, unsupported power state, fixed diagnostics.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Show the Windows version diagnostic.”

**Additional proposed prompts.** English “Tell me the Windows version using the local diagnostic.” · Hinglish “Windows version diagnostic dikhao.” · Hindi “विंडोज़ संस्करण की जाँच दिखाओ।” · invalid or ambiguous “Run an arbitrary shell command.”

### 16. List installed apps · `list_installed_apps`

**Category and capabilities.** desktop / applications. applications.

**Purpose and successful result.** List a small sample of installed Windows apps only when the user asks for a list.

**Implementation.** [neon/desktop/applications/catalog.py:177](../neon/desktop/applications/catalog.py#L177) · ApplicationCatalog.list · [tests/tool_inventory.json:538](../tests/tool_inventory.json#L538).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `limit` | Optional | `{"default": 5, "maximum": 8, "minimum": 1, "type": "integer"}` |  |
| `refresh` | Optional | `{"default": false, "type": "boolean"}` |  |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag false. Static permission policy. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive Windows catalogue and native activation. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Different catalog entries can share a name. Use a uniquely resolved trusted application. Launch can start a process or foreground an existing app. Local observation; results can contain private metadata.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L486).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_application_tools.py:50](../tests/test_application_tools.py#L50) · test_alias_resolution_bounded_listing_and_cache_refresh; [tests/test_application_tools.py:149](../tests/test_application_tools.py#L149) · test_agent_typed_and_voice_launch_are_grounded_in_examined_results; [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response. Coverage signals inferred from test names: Voice. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize explicit launch, duplicate name, stale selection, unavailable app.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “List up to five installed apps.”

**Additional proposed prompts.** English “Give me a short sample of installed apps.” · Hinglish “Kuch installed apps dikhao.” · Hindi “कुछ इंस्टॉल किए हुए ऐप दिखाओ।” · invalid or ambiguous “List every application from the internet.”

### 17. Find application · `find_application`

**Category and capabilities.** desktop / applications. applications.

**Purpose and successful result.** Find a Windows app by name before launching it. Ask the user to choose if ambiguous.

**Implementation.** [neon/desktop/applications/catalog.py:182](../neon/desktop/applications/catalog.py#L182) · ApplicationCatalog.find · [tests/tool_inventory.json:575](../tests/tool_inventory.json#L575).

**Registered parameters.** Required fields are `query`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `kind` | Optional | `{"anyOf": [{"enum": ["win32", "packaged"], "type": "string"}, {"type": "null"}], "default": null}` | Use when the user chooses a match by type. |
| `query` | Required | `{"maxLength": 100, "minLength": 1, "type": "string"}` | Application name or common alias. |
| `refresh` | Optional | `{"default": false, "type": "boolean"}` |  |
| `source` | Optional | `{"anyOf": [{"enum": ["Windows AppsFolder", "Start Menu", "App Paths", "Windows registration", "Known installation location"], "type": "string"}, {"type": "null"}], "default": null}` | Use when the user chooses a match by source. |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag false. Static permission policy. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive Windows catalogue and native activation. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Different catalog entries can share a name. Use a uniquely resolved trusted application. Launch can start a process or foreground an existing app. Local observation; results can contain private metadata.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L485).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_application_tools.py:50](../tests/test_application_tools.py#L50) · test_alias_resolution_bounded_listing_and_cache_refresh; [tests/test_application_tools.py:72](../tests/test_application_tools.py#L72) · test_duplicates_and_ambiguous_names_are_reported; [tests/test_application_tools.py:104](../tests/test_application_tools.py#L104) · test_launch_requires_confirmation_and_known_identifier; [tests/test_application_tools.py:128](../tests/test_application_tools.py#L128) · test_cancelled_before_launch_or_prevented_duplicate. Coverage signals inferred from test names: Success, Ambiguity, Approval, Cancellation, Failure, Repeat, Voice, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize explicit launch, duplicate name, stale selection, unavailable app.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Find Notepad.”

**Additional proposed prompts.** English “Look up Calculator in installed apps.” · Hinglish “Notepad dhoondo.” · Hindi “नोटपैड ढूँढो।” · invalid or ambiguous “Find the program I mean.”

**Tool-specific note.** A duplicate application name can return candidates without a launch.

### 18. Launch application · `launch_application`

**Category and capabilities.** desktop / applications. applications.

**Purpose and successful result.** Open one Windows app by discovery ID on an explicit user request. Some apps require typed confirmation.

**Implementation.** [neon/desktop/applications/catalog.py:290](../neon/desktop/applications/catalog.py#L290) · ApplicationCatalog.launch · [tests/tool_inventory.json:652](../tests/tool_inventory.json#L652).

**Registered parameters.** Required fields are `app_id`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `app_id` | Required | `{"pattern": "^app_[0-9a-f]{32}$", "type": "string"}` | Exact ID from a unique find_application match. |
| `new_window` | Optional | `{"default": false, "type": "boolean"}` |  |

Additional properties `false`.

**Permission and authorization.** `confirm`. Request-evidence flag true. [neon/desktop/applications/catalog.py:239](../neon/desktop/applications/catalog.py#L239) · ApplicationCatalog.request_permission. Typed approval when effective level requires it; use y to approve or n to decline. A narrowly scoped low-risk exception is implemented.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive Windows catalogue and native activation. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Different catalog entries can share a name. Use a uniquely resolved trusted application. Launch can start a process or foreground an existing app. May change local state or save an artifact as described above.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L487).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_application_tools.py:72](../tests/test_application_tools.py#L72) · test_duplicates_and_ambiguous_names_are_reported; [tests/test_application_tools.py:95](../tests/test_application_tools.py#L95) · test_malicious_launch_arguments_rejected_before_confirmation; [tests/test_application_tools.py:104](../tests/test_application_tools.py#L104) · test_launch_requires_confirmation_and_known_identifier; [tests/test_application_tools.py:128](../tests/test_application_tools.py#L128) · test_cancelled_before_launch_or_prevented_duplicate. Coverage signals inferred from test names: Success, Invalid, Ambiguity, Denial, Approval, Cancellation, Failure, Repeat, Voice, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize explicit launch, duplicate name, stale selection, unavailable app.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Open the Notepad result I selected.”

**Additional proposed prompts.** English “Launch the application I just selected.” · Hinglish “Jo Notepad result select kiya hai use kholo.” · Hindi “चुना हुआ नोटपैड ऐप खोलो।” · invalid or ambiguous “Open either of the two matches.”

**Proposed confirmation test.** Review the displayed target and type n to decline. In a controlled fixture, repeat for the same intended target and type y at the new prompt to approve.

**Tool-specific note.** Trusted installed apps can be eligible for the low-risk exception. A direct executable or all-launch policy can require typed approval.

### 19. List running apps · `list_running_apps`

**Category and capabilities.** desktop / windows. windows.

**Purpose and successful result.** List running user-facing apps and their visible window counts.

**Implementation.** [neon/desktop/windows/service.py:244](../neon/desktop/windows/service.py#L244) · WindowService.list_apps · [tests/tool_inventory.json:691](../tests/tool_inventory.json#L691).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `limit` | Optional | `{"default": 8, "maximum": 12, "minimum": 1, "type": "integer"}` |  |
| `query` | Optional | `{"anyOf": [{"maxLength": 100, "minLength": 1, "type": "string"}, {"type": "null"}], "default": null}` |  |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag false. Static permission policy. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive desktop and eligible native window handles. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Target a discoverable window; same-process, stale or elevated targets can be unavailable. Close can affect unsaved work. Local observation; results can contain private metadata.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L559).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response; [tests/test_window_tools.py:32](../tests/test_window_tools.py#L32) · test_discovery_exposes_application_and_state_without_private_window_data; [tests/test_window_tools.py:572](../tests/test_window_tools.py#L572) · test_compound_read_only_windows_keep_native_continuation. Coverage signals inferred from test names: none found. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize two same-app windows, refused focus, stale handle, close rejection.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Which apps are running?”

**Additional proposed prompts.** English “List running apps with visible windows.” · Hinglish “Kaun se apps chal rahe hain?” · Hindi “कौन से ऐप चल रहे हैं?” · invalid or ambiguous “Stop every running app.”

### 20. List open windows · `list_open_windows`

**Category and capabilities.** desktop / windows. windows.

**Purpose and successful result.** List window IDs and states, optionally by exact app name or catalog ID.

**Implementation.** [neon/desktop/windows/service.py:219](../neon/desktop/windows/service.py#L219) · WindowService.list_windows · [tests/tool_inventory.json:737](../tests/tool_inventory.json#L737).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `application_id` | Optional | `{"anyOf": [{"pattern": "^app_[0-9a-f]{32}$", "type": "string"}, {"type": "null"}], "default": null}` |  |
| `limit` | Optional | `{"default": 8, "maximum": 12, "minimum": 1, "type": "integer"}` |  |
| `offset` | Optional | `{"default": 0, "exclusiveMaximum": 384, "minimum": 0, "type": "integer"}` |  |
| `query` | Optional | `{"anyOf": [{"maxLength": 100, "minLength": 1, "type": "string"}, {"type": "null"}], "default": null}` |  |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag false. Static permission policy. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive desktop and eligible native window handles. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Target a discoverable window; same-process, stale or elevated targets can be unavailable. Close can affect unsaved work. Local observation; results can contain private metadata.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L560).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response; [tests/test_tool_registry_cache.py:124](../tests/test_tool_registry_cache.py#L124) · test_workflow_visibility_follows_registered_dependencies; [tests/test_window_tools.py:32](../tests/test_window_tools.py#L32) · test_discovery_exposes_application_and_state_without_private_window_data; [tests/test_window_tools.py:130](../tests/test_window_tools.py#L130) · test_window_dedup_and_current_intent_validation. Coverage signals inferred from test names: Missing, Failure, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize two same-app windows, refused focus, stale handle, close rejection.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “List the open Notepad windows.”

**Additional proposed prompts.** English “Show all visible application windows.” · Hinglish “Notepad ki open windows dikhao.” · Hindi “नोटपैड की खुली विंडो दिखाओ।” · invalid or ambiguous “Show the windows on another desktop.”

### 21. Get active window · `get_active_window`

**Category and capabilities.** desktop / windows. windows.

**Purpose and successful result.** Read the current foreground app window.

**Implementation.** [neon/desktop/windows/service.py:261](../neon/desktop/windows/service.py#L261) · WindowService.active · [tests/tool_inventory.json:803](../tests/tool_inventory.json#L803).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| None | — | — | Empty object |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag false. Static permission policy. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive desktop and eligible native window handles. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Target a discoverable window; same-process, stale or elevated targets can be unavailable. Close can affect unsaved work. Local observation; results can contain private metadata.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L561).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response; [tests/test_window_tools.py:32](../tests/test_window_tools.py#L32) · test_discovery_exposes_application_and_state_without_private_window_data; [tests/test_window_tools.py:502](../tests/test_window_tools.py#L502) · test_compound_window_plan_observes_after_actions_once; [tests/test_window_tools.py:572](../tests/test_window_tools.py#L572) · test_compound_read_only_windows_keep_native_continuation. Coverage signals inferred from test names: Invalid, Denial, Approval, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize two same-app windows, refused focus, stale handle, close rejection.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Which window is in front?”

**Additional proposed prompts.** English “Show the foreground window.” · Hinglish “Abhi foreground mein kaunsi window hai?” · Hindi “सबसे आगे कौन सी विंडो है?” · invalid or ambiguous “Show the active window on another computer.”

### 22. Focus window · `focus_window`

**Category and capabilities.** desktop / windows. windows.

**Purpose and successful result.** Focus the explicitly requested window.

**Implementation.** [neon/desktop/windows/service.py:297](../neon/desktop/windows/service.py#L297) · WindowService.perform · [tests/tool_inventory.json:827](../tests/tool_inventory.json#L827).

**Registered parameters.** Required fields are `window_id`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `window_id` | Required | `{"pattern": "^win_[0-9a-f]{32}$", "type": "string"}` |  |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/windows/service.py:267](../neon/desktop/windows/service.py#L267) · WindowService.permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive desktop and eligible native window handles. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Target a discoverable window; same-process, stale or elevated targets can be unavailable. Close can affect unsaved work. May change local state or save an artifact as described above.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L562).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response; [tests/test_window_tools.py:109](../tests/test_window_tools.py#L109) · test_manage_window_workflow_cannot_override_registered_tool_permission; [tests/test_window_tools.py:130](../tests/test_window_tools.py#L130) · test_window_dedup_and_current_intent_validation; [tests/test_window_tools.py:335](../tests/test_window_tools.py#L335) · test_natural_window_actions_resolve_current_notepad_locally. Coverage signals inferred from test names: Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize two same-app windows, refused focus, stale handle, close rejection.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Focus the selected Notepad window.”

**Additional proposed prompts.** English “Bring my selected Calculator window forward.” · Hinglish “Selected Notepad window focus karo.” · Hindi “चुनी हुई नोटपैड विंडो को सामने लाओ।” · invalid or ambiguous “Focus one of these two Notepad windows.”

### 23. Minimize window · `minimize_window`

**Category and capabilities.** desktop / windows. windows.

**Purpose and successful result.** Minimize the explicitly requested window.

**Implementation.** [neon/desktop/windows/service.py:297](../neon/desktop/windows/service.py#L297) · WindowService.perform · [tests/tool_inventory.json:860](../tests/tool_inventory.json#L860).

**Registered parameters.** Required fields are `window_id`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `window_id` | Required | `{"pattern": "^win_[0-9a-f]{32}$", "type": "string"}` |  |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/windows/service.py:267](../neon/desktop/windows/service.py#L267) · WindowService.permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive desktop and eligible native window handles. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Target a discoverable window; same-process, stale or elevated targets can be unavailable. Close can affect unsaved work. May change local state or save an artifact as described above.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L562).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response. Coverage signals inferred from test names: none found. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize two same-app windows, refused focus, stale handle, close rejection.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Minimize the selected Notepad window.”

**Additional proposed prompts.** English “Minimize the active Notepad window.” · Hinglish “Selected Notepad window minimize karo.” · Hindi “चुनी हुई नोटपैड विंडो छोटी करो।” · invalid or ambiguous “Minimize it, with no uniquely recent window.”

### 24. Maximize window · `maximize_window`

**Category and capabilities.** desktop / windows. windows.

**Purpose and successful result.** Maximize the explicitly requested window.

**Implementation.** [neon/desktop/windows/service.py:297](../neon/desktop/windows/service.py#L297) · WindowService.perform · [tests/tool_inventory.json:893](../tests/tool_inventory.json#L893).

**Registered parameters.** Required fields are `window_id`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `window_id` | Required | `{"pattern": "^win_[0-9a-f]{32}$", "type": "string"}` |  |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/windows/service.py:267](../neon/desktop/windows/service.py#L267) · WindowService.permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive desktop and eligible native window handles. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Target a discoverable window; same-process, stale or elevated targets can be unavailable. Close can affect unsaved work. May change local state or save an artifact as described above.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L562).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response; [tests/test_window_tools.py:335](../tests/test_window_tools.py#L335) · test_natural_window_actions_resolve_current_notepad_locally; [tests/test_window_tools.py:375](../tests/test_window_tools.py#L375) · test_open_and_maximize_application_is_one_validated_local_plan. Coverage signals inferred from test names: Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize two same-app windows, refused focus, stale handle, close rejection.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Maximize the selected Notepad window.”

**Additional proposed prompts.** English “Make the selected Calculator window maximized.” · Hinglish “Selected Notepad window maximize karo.” · Hindi “चुनी हुई नोटपैड विंडो बड़ी करो।” · invalid or ambiguous “Maximize all similar windows at once.”

### 25. Restore window · `restore_window`

**Category and capabilities.** desktop / windows. windows.

**Purpose and successful result.** Restore the explicitly requested window.

**Implementation.** [neon/desktop/windows/service.py:297](../neon/desktop/windows/service.py#L297) · WindowService.perform · [tests/tool_inventory.json:926](../tests/tool_inventory.json#L926).

**Registered parameters.** Required fields are `window_id`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `window_id` | Required | `{"pattern": "^win_[0-9a-f]{32}$", "type": "string"}` |  |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/windows/service.py:267](../neon/desktop/windows/service.py#L267) · WindowService.permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive desktop and eligible native window handles. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Target a discoverable window; same-process, stale or elevated targets can be unavailable. Close can affect unsaved work. May change local state or save an artifact as described above.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L562).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response; [tests/test_window_tools.py:335](../tests/test_window_tools.py#L335) · test_natural_window_actions_resolve_current_notepad_locally. Coverage signals inferred from test names: none found. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize two same-app windows, refused focus, stale handle, close rejection.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Restore the selected Notepad window.”

**Additional proposed prompts.** English “Return the selected maximized window to normal size.” · Hinglish “Selected Notepad window normal size mein lao.” · Hindi “चुनी हुई नोटपैड विंडो को सामान्य आकार में लाओ।” · invalid or ambiguous “Restore it, with no uniquely recent window.”

### 26. Close window · `close_window`

**Category and capabilities.** desktop / windows. windows.

**Purpose and successful result.** Close the explicitly requested window.

**Implementation.** [neon/desktop/windows/service.py:297](../neon/desktop/windows/service.py#L297) · WindowService.perform · [tests/tool_inventory.json:959](../tests/tool_inventory.json#L959).

**Registered parameters.** Required fields are `window_id`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `window_id` | Required | `{"pattern": "^win_[0-9a-f]{32}$", "type": "string"}` |  |

Additional properties `false`.

**Permission and authorization.** `confirm`. Request-evidence flag true. [neon/desktop/windows/service.py:267](../neon/desktop/windows/service.py#L267) · WindowService.permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive desktop and eligible native window handles. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Target a discoverable window; same-process, stale or elevated targets can be unavailable. Close can affect unsaved work. May change local state or save an artifact as described above.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L562).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_intent_router.py:142](../tests/test_intent_router.py#L142) · test_narrow_window_route_preserves_confirmation; [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response; [tests/test_window_tools.py:402](../tests/test_window_tools.py#L402) · test_window_routing_does_not_act_on_conflicting_provider_action. Coverage signals inferred from test names: Approval. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize two same-app windows, refused focus, stale handle, close rejection.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Close the selected disposable Notepad window.”

**Additional proposed prompts.** English “Ask before closing my selected test window.” · Hinglish “Selected test Notepad window band karo.” · Hindi “चुनी हुई परीक्षण नोटपैड विंडो बंद करो।” · invalid or ambiguous “Close it, when several windows match.”

**Proposed confirmation test.** Review the displayed target and type n to decline. In a controlled fixture, repeat for the same intended target and type y at the new prompt to approve.

**Tool-specific note.** Closing can trigger an application-owned save dialog. Review that dialog in Windows.

### 27. Show desktop · `show_desktop`

**Category and capabilities.** desktop / windows. windows.

**Purpose and successful result.** Show the desktop by minimizing discoverable application windows.

**Implementation.** [neon/desktop/windows/service.py:297](../neon/desktop/windows/service.py#L297) · WindowService.perform · [tests/tool_inventory.json:992](../tests/tool_inventory.json#L992).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| None | — | — | Empty object |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/windows/service.py:267](../neon/desktop/windows/service.py#L267) · WindowService.permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive desktop and eligible native window handles. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Target a discoverable window; same-process, stale or elevated targets can be unavailable. Close can affect unsaved work. May change local state or save an artifact as described above.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L563).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response; [tests/test_window_tools.py:161](../tests/test_window_tools.py#L161) · test_show_desktop_uses_explicit_guard_and_local_outcome; [tests/test_window_tools.py:171](../tests/test_window_tools.py#L171) · test_missing_window_apis_yield_structured_unsupported; [tests/test_window_tools.py:242](../tests/test_window_tools.py#L242) · test_native_show_desktop_requires_observed_minimized_windows. Coverage signals inferred from test names: Missing, Failure. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize two same-app windows, refused focus, stale handle, close rejection.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Show the desktop.”

**Additional proposed prompts.** English “Minimize discoverable windows to reveal my desktop.” · Hinglish “Desktop dikhao.” · Hindi “डेस्कटॉप दिखाओ।” · invalid or ambiguous “Show the desktop on a remote computer.”

### 28. Get volume · `get_volume`

**Category and capabilities.** desktop / audio / brightness. audio.

**Purpose and successful result.** Read default playback volume percent.

**Implementation.** [neon/desktop/output/controls.py:183](../neon/desktop/output/controls.py#L183) · OutputControl.audio · [tests/tool_inventory.json:1016](../tests/tool_inventory.json#L1016).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| None | — | — | Empty object |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag false. Static permission policy. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Windows endpoint audio and supported monitor controls. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Targets default playback or a selected compatible display. Settings affect the current user/device and may be limited by hardware. Local observation; results can contain private metadata.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L608).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_output_controls.py:82](../tests/test_output_controls.py#L82) · test_volume_boundaries_relative_defaults_and_readback; [tests/test_output_controls.py:190](../tests/test_output_controls.py#L190) · test_missing_output_hardware_returns_structured_unsupported; [tests/test_output_controls.py:271](../tests/test_output_controls.py#L271) · test_typed_and_voice_controls_use_one_request_with_local_feedback; [tests/test_output_controls.py:452](../tests/test_output_controls.py#L452) · test_capabilities_report_observed_output_support. Coverage signals inferred from test names: Success, Missing, Failure, Voice. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize endpoint unavailable, bounds, multiple monitors, brightness floor.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “What is the playback volume?”

**Additional proposed prompts.** English “Show the current default playback level.” · Hinglish “Playback volume kitna hai?” · Hindi “प्लेबैक की आवाज़ कितनी है?” · invalid or ambiguous “Tell me how loud the speakers sound across the room.”

### 29. Set volume · `set_volume`

**Category and capabilities.** desktop / audio / brightness. audio.

**Purpose and successful result.** Set explicitly requested playback volume percent.

**Implementation.** [neon/desktop/output/controls.py:183](../neon/desktop/output/controls.py#L183) · OutputControl.audio · [tests/tool_inventory.json:1040](../tests/tool_inventory.json#L1040).

**Registered parameters.** Required fields are `percent`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `percent` | Required | `{"maximum": 100, "minimum": 0, "type": "integer"}` |  |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/output/controls.py:155](../neon/desktop/output/controls.py#L155) · _authorize. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Windows endpoint audio and supported monitor controls. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Targets default playback or a selected compatible display. Settings affect the current user/device and may be limited by hardware. May change local state or save an artifact as described above.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L609).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_gemini.py:188](../tests/test_gemini.py#L188) · test_desktop_plan_preserves_whole_number_arguments_from_gemini_struct; [tests/test_output_controls.py:66](../tests/test_output_controls.py#L66) · test_schema_rejects_invalid_absolute_volume_before_dispatch; [tests/test_output_controls.py:82](../tests/test_output_controls.py#L82) · test_volume_boundaries_relative_defaults_and_readback; [tests/test_output_controls.py:105](../tests/test_output_controls.py#L105) · test_cancellation_during_output_probe_prevents_dispatch. Coverage signals inferred from test names: Invalid, Ambiguity, Denial, Cancellation, Failure, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize endpoint unavailable, bounds, multiple monitors, brightness floor.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Set playback volume to 30 percent.”

**Additional proposed prompts.** English “Put playback volume at 50 percent.” · Hinglish “Playback volume 30 percent karo.” · Hindi “प्लेबैक की आवाज़ 30 प्रतिशत करो।” · invalid or ambiguous “Set playback volume to 200 percent.”

### 30. Adjust volume · `adjust_volume`

**Category and capabilities.** desktop / audio / brightness. audio.

**Purpose and successful result.** Adjust default playback volume by percentage points.

**Implementation.** [neon/desktop/output/controls.py:183](../neon/desktop/output/controls.py#L183) · OutputControl.audio · [tests/tool_inventory.json:1074](../tests/tool_inventory.json#L1074).

**Registered parameters.** Required fields are `direction`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `amount` | Optional | `{"default": 10, "maximum": 100, "minimum": 0, "type": "integer"}` |  |
| `direction` | Required | `{"enum": ["increase", "decrease"], "type": "string"}` |  |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/output/controls.py:155](../neon/desktop/output/controls.py#L155) · _authorize. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Windows endpoint audio and supported monitor controls. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Targets default playback or a selected compatible display. Settings affect the current user/device and may be limited by hardware. May change local state or save an artifact as described above.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L610).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_intent_router.py:217](../tests/test_intent_router.py#L217) · test_credible_close_scores_use_bounded_group_union; [tests/test_output_controls.py:82](../tests/test_output_controls.py#L82) · test_volume_boundaries_relative_defaults_and_readback; [tests/test_output_controls.py:127](../tests/test_output_controls.py#L127) · test_spoken_volume_variants_execute_the_default_decrease; [tests/test_output_controls.py:148](../tests/test_output_controls.py#L148) · test_spoken_volume_variants_still_require_direct_matching_evidence. Coverage signals inferred from test names: Ambiguity, Cancellation, Repeat, Voice, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize endpoint unavailable, bounds, multiple monitors, brightness floor.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Lower playback volume by five points.”

**Additional proposed prompts.** English “Raise playback volume by ten points.” · Hinglish “Volume paanch points kam karo.” · Hindi “आवाज़ पाँच अंक कम करो।” · invalid or ambiguous “Change the volume, with no direction or amount.”

### 31. Get mute status · `get_mute_status`

**Category and capabilities.** desktop / audio / brightness. audio.

**Purpose and successful result.** Read default playback mute status.

**Implementation.** [neon/desktop/output/controls.py:183](../neon/desktop/output/controls.py#L183) · OutputControl.audio · [tests/tool_inventory.json:1117](../tests/tool_inventory.json#L1117).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| None | — | — | Empty object |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag false. Static permission policy. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Windows endpoint audio and supported monitor controls. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Targets default playback or a selected compatible display. Settings affect the current user/device and may be limited by hardware. Local observation; results can contain private metadata.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L608).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_output_controls.py:90](../tests/test_output_controls.py#L90) · test_mute_unmute_operate_on_playback_without_adjusting_volume; [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response. Coverage signals inferred from test names: none found. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize endpoint unavailable, bounds, multiple monitors, brightness floor.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Is playback muted?”

**Additional proposed prompts.** English “Show the current mute state.” · Hinglish “Playback mute hai kya?” · Hindi “क्या प्लेबैक म्यूट है?” · invalid or ambiguous “Is the microphone muted?”

### 32. Mute audio · `mute_audio`

**Category and capabilities.** desktop / audio / brightness. audio.

**Purpose and successful result.** Mute the default playback device.

**Implementation.** [neon/desktop/output/controls.py:183](../neon/desktop/output/controls.py#L183) · OutputControl.audio · [tests/tool_inventory.json:1141](../tests/tool_inventory.json#L1141).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| None | — | — | Empty object |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/output/controls.py:155](../neon/desktop/output/controls.py#L155) · _authorize. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Windows endpoint audio and supported monitor controls. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Targets default playback or a selected compatible display. Settings affect the current user/device and may be limited by hardware. May change local state or save an artifact as described above.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L608).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_output_controls.py:90](../tests/test_output_controls.py#L90) · test_mute_unmute_operate_on_playback_without_adjusting_volume; [tests/test_output_controls.py:105](../tests/test_output_controls.py#L105) · test_cancellation_during_output_probe_prevents_dispatch; [tests/test_output_controls.py:164](../tests/test_output_controls.py#L164) · test_permission_rejects_unauthorized_actions_or_parameters; [tests/test_output_controls.py:190](../tests/test_output_controls.py#L190) · test_missing_output_hardware_returns_structured_unsupported. Coverage signals inferred from test names: Success, Invalid, Missing, Denial, Cancellation, Failure, Voice. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize endpoint unavailable, bounds, multiple monitors, brightness floor.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Mute the playback device.”

**Additional proposed prompts.** English “Turn playback mute on.” · Hinglish “Playback mute karo.” · Hindi “प्लेबैक म्यूट करो।” · invalid or ambiguous “Mute everything including the microphone.”

### 33. Unmute audio · `unmute_audio`

**Category and capabilities.** desktop / audio / brightness. audio.

**Purpose and successful result.** Unmute the default playback device.

**Implementation.** [neon/desktop/output/controls.py:183](../neon/desktop/output/controls.py#L183) · OutputControl.audio · [tests/tool_inventory.json:1165](../tests/tool_inventory.json#L1165).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| None | — | — | Empty object |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/output/controls.py:155](../neon/desktop/output/controls.py#L155) · _authorize. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Windows endpoint audio and supported monitor controls. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Targets default playback or a selected compatible display. Settings affect the current user/device and may be limited by hardware. May change local state or save an artifact as described above.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L608).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_output_controls.py:90](../tests/test_output_controls.py#L90) · test_mute_unmute_operate_on_playback_without_adjusting_volume; [tests/test_output_controls.py:308](../tests/test_output_controls.py#L308) · test_semantic_multi_action_output_plan_is_sequential_and_verified; [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response. Coverage signals inferred from test names: Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize endpoint unavailable, bounds, multiple monitors, brightness floor.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Unmute the playback device.”

**Additional proposed prompts.** English “Turn playback mute off.” · Hinglish “Playback unmute karo.” · Hindi “प्लेबैक का म्यूट हटाओ।” · invalid or ambiguous “Unmute an unnamed secondary endpoint.”

### 34. Get brightness · `get_brightness`

**Category and capabilities.** desktop / audio / brightness. brightness.

**Purpose and successful result.** Read supported Windows display brightness percentages.

**Implementation.** [neon/desktop/output/controls.py:236](../neon/desktop/output/controls.py#L236) · OutputControl.brightness · [tests/tool_inventory.json:1189](../tests/tool_inventory.json#L1189).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `monitor` | Optional | `{"anyOf": [{"pattern": "^(?:internal\|external\|monitor [1-8]\|display_[0-9a-f]{16})$", "type": "string"}, {"type": "null"}], "default": null}` |  |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag false. Static permission policy. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Windows endpoint audio and supported monitor controls. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Targets default playback or a selected compatible display. Settings affect the current user/device and may be limited by hardware. Local observation; results can contain private metadata.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L611).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_output_controls.py:190](../tests/test_output_controls.py#L190) · test_missing_output_hardware_returns_structured_unsupported; [tests/test_output_controls.py:209](../tests/test_output_controls.py#L209) · test_display_choices_and_unsupported_monitor_are_reported_without_guessing; [tests/test_output_controls.py:227](../tests/test_output_controls.py#L227) · test_numbered_display_reordering_rejects_old_advertised_selection; [tests/test_output_controls.py:452](../tests/test_output_controls.py#L452) · test_capabilities_report_observed_output_support. Coverage signals inferred from test names: Success, Invalid, Missing, Denial, Failure. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize endpoint unavailable, bounds, multiple monitors, brightness floor.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “What brightness levels can you read?”

**Additional proposed prompts.** English “Show brightness on supported displays.” · Hinglish “Supported displays ki brightness dikhao.” · Hindi “समर्थित स्क्रीन की चमक दिखाओ।” · invalid or ambiguous “Show brightness of an unsupported monitor.”

### 35. Set brightness · `set_brightness`

**Category and capabilities.** desktop / audio / brightness. brightness.

**Purpose and successful result.** Set brightness on one selected display.

**Implementation.** [neon/desktop/output/controls.py:236](../neon/desktop/output/controls.py#L236) · OutputControl.brightness · [tests/tool_inventory.json:1227](../tests/tool_inventory.json#L1227).

**Registered parameters.** Required fields are `percent`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `monitor` | Optional | `{"anyOf": [{"pattern": "^(?:internal\|external\|monitor [1-8]\|display_[0-9a-f]{16})$", "type": "string"}, {"type": "null"}], "default": null}` |  |
| `percent` | Required | `{"maximum": 100, "minimum": 0, "type": "integer"}` |  |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/output/controls.py:155](../neon/desktop/output/controls.py#L155) · _authorize. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Windows endpoint audio and supported monitor controls. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Targets default playback or a selected compatible display. Settings affect the current user/device and may be limited by hardware. May change local state or save an artifact as described above.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L612).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_intent_router.py:87](../tests/test_intent_router.py#L87) · test_multi_intent_combines_capabilities_and_limits_plan_action_enum; [tests/test_output_controls.py:105](../tests/test_output_controls.py#L105) · test_cancellation_during_output_probe_prevents_dispatch; [tests/test_output_controls.py:164](../tests/test_output_controls.py#L164) · test_permission_rejects_unauthorized_actions_or_parameters; [tests/test_output_controls.py:199](../tests/test_output_controls.py#L199) · test_brightness_floor_and_adjustment_clamp. Coverage signals inferred from test names: Invalid, Ambiguity, Denial, Cancellation, Failure, Voice, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize endpoint unavailable, bounds, multiple monitors, brightness floor.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Set the selected display to 40 percent brightness.”

**Additional proposed prompts.** English “Set brightness to 50 percent on the display I selected.” · Hinglish “Selected display ki brightness 40 percent karo.” · Hindi “चुनी हुई स्क्रीन की चमक 40 प्रतिशत करो।” · invalid or ambiguous “Set brightness to zero percent.”

**Tool-specific note.** The configured minimum brightness and display capability limit changes.

### 36. Adjust brightness · `adjust_brightness`

**Category and capabilities.** desktop / audio / brightness. brightness.

**Purpose and successful result.** Adjust brightness on one display by percentage points.

**Implementation.** [neon/desktop/output/controls.py:236](../neon/desktop/output/controls.py#L236) · OutputControl.brightness · [tests/tool_inventory.json:1274](../tests/tool_inventory.json#L1274).

**Registered parameters.** Required fields are `direction`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `amount` | Optional | `{"default": 10, "maximum": 100, "minimum": 0, "type": "integer"}` |  |
| `direction` | Required | `{"enum": ["increase", "decrease"], "type": "string"}` |  |
| `monitor` | Optional | `{"anyOf": [{"pattern": "^(?:internal\|external\|monitor [1-8]\|display_[0-9a-f]{16})$", "type": "string"}, {"type": "null"}], "default": null}` |  |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/output/controls.py:155](../neon/desktop/output/controls.py#L155) · _authorize. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Windows endpoint audio and supported monitor controls. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Targets default playback or a selected compatible display. Settings affect the current user/device and may be limited by hardware. May change local state or save an artifact as described above.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L613).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_intent_router.py:217](../tests/test_intent_router.py#L217) · test_credible_close_scores_use_bounded_group_union; [tests/test_output_controls.py:199](../tests/test_output_controls.py#L199) · test_brightness_floor_and_adjustment_clamp; [tests/test_output_controls.py:271](../tests/test_output_controls.py#L271) · test_typed_and_voice_controls_use_one_request_with_local_feedback; [tests/test_output_controls.py:292](../tests/test_output_controls.py#L292) · test_semantic_output_paraphrases_use_same_local_tool_path. Coverage signals inferred from test names: Voice. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize endpoint unavailable, bounds, multiple monitors, brightness floor.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Lower the selected display brightness by five points.”

**Additional proposed prompts.** English “Raise brightness on the selected display by ten points.” · Hinglish “Selected display ki brightness paanch points kam karo.” · Hindi “चुनी हुई स्क्रीन की चमक पाँच अंक कम करो।” · invalid or ambiguous “Change display brightness with no amount or direction.”

**Tool-specific note.** The configured brightness floor can limit downward adjustments.

### 37. Search files · `search_files`

**Category and capabilities.** filesystem / file discovery. file_discovery.

**Purpose and successful result.** Search file names and metadata in bounded local folders.

**Implementation.** [neon/desktop/filesystem/discovery.py:443](../neon/desktop/filesystem/discovery.py#L443) · FileDiscovery.search · [tests/tool_inventory.json:1330](../tests/tool_inventory.json#L1330).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `depth` | Optional | `{"default": 5, "maximum": 8, "minimum": 0, "type": "integer"}` |  |
| `extensions` | Optional | `{"items": {"type": "string"}, "maxItems": 8, "type": "array"}` | File suffixes such as pdf or java, without a dot. |
| `file_type` | Optional | `{"anyOf": [{"enum": ["document", "spreadsheet", "presentation", "image", "audio", "video", "code", "archive"], "type": "string"}, {"type": "null"}], "default": null}` |  |
| `limit` | Optional | `{"default": 10, "maximum": 20, "minimum": 1, "type": "integer"}` |  |
| `location` | Optional | `{"default": "personal", "maxLength": 260, "type": "string"}` | Known folder, personal, or an absolute local directory supplied by the user. |
| `max_bytes` | Optional | `{"anyOf": [{"minimum": 0, "type": "integer"}, {"type": "null"}], "default": null}` |  |
| `min_bytes` | Optional | `{"anyOf": [{"minimum": 0, "type": "integer"}, {"type": "null"}], "default": null}` |  |
| `modified_after` | Optional | `{"anyOf": [{"pattern": "^\\d{4}-\\d{2}-\\d{2}$", "type": "string"}, {"type": "null"}], "default": null}` | Inclusive local date, YYYY-MM-DD. |
| `modified_before` | Optional | `{"anyOf": [{"pattern": "^\\d{4}-\\d{2}-\\d{2}$", "type": "string"}, {"type": "null"}], "default": null}` | Exclusive local date, YYYY-MM-DD. |
| `next_page` | Optional | `{"default": false, "type": "boolean"}` | Continue the same recent local search. Supply no other arguments. |
| `offset` | Optional | `{"default": 0, "maximum": 200, "minimum": 0, "type": "integer"}` |  |
| `order` | Optional | `{"default": "relevance", "enum": ["relevance", "newest", "name"], "type": "string"}` |  |
| `query` | Optional | `{"anyOf": [{"maxLength": 120, "minLength": 1, "type": "string"}, {"type": "null"}], "default": null}` |  |
| `scope_folder` | Optional | `{"anyOf": [{"maxLength": 100, "minLength": 1, "type": "string"}, {"type": "null"}], "default": null}` | Literal name of an enclosing folder the user named. |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag true. [neon/desktop/filesystem/discovery.py:547](../neon/desktop/filesystem/discovery.py#L547) · FileDiscovery.permission. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Bounded local paths and recent result context. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Search can be partial. Windows permissions, protected paths and unsupported formats can prevent traversal/opening. Open delegates to Windows. Local observation; results can contain private metadata.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L668).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_file_discovery.py:23](../tests/test_file_discovery.py#L23) · test_semantic_discovery_stays_local; [tests/test_file_discovery.py:41](../tests/test_file_discovery.py#L41) · test_rank_filters_size_dates_and_extension; [tests/test_file_discovery.py:61](../tests/test_file_discovery.py#L61) · test_pagination_and_bounded_inaccessible_scope; [tests/test_file_discovery.py:83](../tests/test_file_discovery.py#L83) · test_duplicate_names_clarify_then_select_second_locally. Coverage signals inferred from test names: Success, Invalid, Missing, Ambiguity, Denial, Approval, Cancellation, Failure, Repeat, Voice, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize pagination, missing result, restricted path, unsupported extensions.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Find report.pdf in Documents.”

**Additional proposed prompts.** English “Search Documents for draft.txt.” · Hinglish “Documents mein report.pdf dhoondo.” · Hindi “Documents में report.pdf ढूँढो।” · invalid or ambiguous “Find the file in a protected Windows directory.”

### 38. Search folders · `search_folders`

**Category and capabilities.** filesystem / file discovery. file_discovery.

**Purpose and successful result.** Search folder names in bounded local folders.

**Implementation.** [neon/desktop/filesystem/discovery.py:443](../neon/desktop/filesystem/discovery.py#L443) · FileDiscovery.search · [tests/tool_inventory.json:1513](../tests/tool_inventory.json#L1513).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `depth` | Optional | `{"default": 5, "maximum": 8, "minimum": 0, "type": "integer"}` |  |
| `limit` | Optional | `{"default": 10, "maximum": 20, "minimum": 1, "type": "integer"}` |  |
| `location` | Optional | `{"default": "personal", "maxLength": 260, "type": "string"}` | Known folder, personal, or an absolute local directory supplied by the user. |
| `modified_after` | Optional | `{"anyOf": [{"pattern": "^\\d{4}-\\d{2}-\\d{2}$", "type": "string"}, {"type": "null"}], "default": null}` | Inclusive local date, YYYY-MM-DD. |
| `modified_before` | Optional | `{"anyOf": [{"pattern": "^\\d{4}-\\d{2}-\\d{2}$", "type": "string"}, {"type": "null"}], "default": null}` | Exclusive local date, YYYY-MM-DD. |
| `next_page` | Optional | `{"default": false, "type": "boolean"}` | Continue the same recent local search. Supply no other arguments. |
| `offset` | Optional | `{"default": 0, "maximum": 200, "minimum": 0, "type": "integer"}` |  |
| `order` | Optional | `{"default": "relevance", "enum": ["relevance", "newest", "name"], "type": "string"}` |  |
| `query` | Optional | `{"anyOf": [{"maxLength": 120, "minLength": 1, "type": "string"}, {"type": "null"}], "default": null}` |  |
| `scope_folder` | Optional | `{"anyOf": [{"maxLength": 100, "minLength": 1, "type": "string"}, {"type": "null"}], "default": null}` | Literal name of an enclosing folder the user named. |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag true. [neon/desktop/filesystem/discovery.py:547](../neon/desktop/filesystem/discovery.py#L547) · FileDiscovery.permission. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Bounded local paths and recent result context. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Search can be partial. Windows permissions, protected paths and unsupported formats can prevent traversal/opening. Open delegates to Windows. Local observation; results can contain private metadata.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L669).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_file_discovery.py:23](../tests/test_file_discovery.py#L23) · test_semantic_discovery_stays_local; [tests/test_file_discovery.py:397](../tests/test_file_discovery.py#L397) · test_polite_named_enclosing_folder_is_scoped_locally; [tests/test_file_discovery.py:423](../tests/test_file_discovery.py#L423) · test_legacy_can_you_open_it_binds_previous_folder; [tests/test_file_discovery.py:470](../tests/test_file_discovery.py#L470) · test_bad_enclosing_folder_scope_does_not_broaden_search. Coverage signals inferred from test names: none found. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize pagination, missing result, restricted path, unsupported extensions.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Find a folder named Samples in Documents.”

**Additional proposed prompts.** English “Look for the Projects folder in Documents.” · Hinglish “Documents mein Samples folder dhoondo.” · Hindi “Documents में Samples फ़ोल्डर ढूँढो।” · invalid or ambiguous “Find the folder somewhere on the network.”

### 39. List directory · `list_directory`

**Category and capabilities.** filesystem / file discovery. file_discovery.

**Purpose and successful result.** List one known or user-named local directory, or select a recent folder result.

**Implementation.** [neon/desktop/filesystem/discovery.py:466](../neon/desktop/filesystem/discovery.py#L466) · FileDiscovery.list_directory · [tests/tool_inventory.json:1639](../tests/tool_inventory.json#L1639).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `kind` | Optional | `{"default": "all", "enum": ["file", "folder", "all"], "type": "string"}` |  |
| `limit` | Optional | `{"default": 10, "maximum": 20, "minimum": 1, "type": "integer"}` |  |
| `location` | Optional | `{"anyOf": [{"maxLength": 260, "type": "string"}, {"type": "null"}], "default": null}` | Known folder or absolute local directory from the user. For list_directory, drives lists available local drives. Otherwise select a recent folder result. |
| `next_page` | Optional | `{"default": false, "type": "boolean"}` | Continue the same recent local search. Supply no other arguments. |
| `offset` | Optional | `{"default": 0, "maximum": 200, "minimum": 0, "type": "integer"}` |  |
| `selection` | Optional | `{"anyOf": [{"enum": ["only", "newest"], "type": "string"}, {"type": "integer"}], "default": "only"}` | Use only for a unique target, newest when explicitly requested, or the user's one-based result number. |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag true. [neon/desktop/filesystem/discovery.py:547](../neon/desktop/filesystem/discovery.py#L547) · FileDiscovery.permission. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Bounded local paths and recent result context. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Search can be partial. Windows permissions, protected paths and unsupported formats can prevent traversal/opening. Open delegates to Windows. Local observation; results can contain private metadata.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L670).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_file_discovery.py:123](../tests/test_file_discovery.py#L123) · test_open_downloads_and_list_results_in_one_plan; [tests/test_file_discovery.py:154](../tests/test_file_discovery.py#L154) · test_unsafe_locations_fail_preflight; [tests/test_file_discovery.py:163](../tests/test_file_discovery.py#L163) · test_unmentioned_custom_directory_denied_even_without_request; [tests/test_file_discovery.py:290](../tests/test_file_discovery.py#L290) · test_lists_local_drives_without_scanning_them. Coverage signals inferred from test names: Invalid, Denial, Failure, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize pagination, missing result, restricted path, unsupported extensions.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “List the contents of Documents.”

**Additional proposed prompts.** English “Show files and folders under Downloads.” · Hinglish “Documents folder ki list dikhao.” · Hindi “Documents फ़ोल्डर की सामग्री दिखाओ।” · invalid or ambiguous “List a remote share.”

### 40. Get file info · `get_file_info`

**Category and capabilities.** filesystem / file discovery. file_discovery.

**Purpose and successful result.** Read metadata for a result selected by the user from a recent local search.

**Implementation.** [neon/desktop/filesystem/discovery.py:502](../neon/desktop/filesystem/discovery.py#L502) · FileDiscovery.info · [tests/tool_inventory.json:1725](../tests/tool_inventory.json#L1725).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `selection` | Optional | `{"anyOf": [{"enum": ["only", "newest"], "type": "string"}, {"type": "integer"}], "default": "only"}` | Use only for a unique target, newest when explicitly requested, or the user's one-based result number. |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag true. [neon/desktop/filesystem/discovery.py:547](../neon/desktop/filesystem/discovery.py#L547) · FileDiscovery.permission. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Bounded local paths and recent result context. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Search can be partial. Windows permissions, protected paths and unsupported formats can prevent traversal/opening. Open delegates to Windows. Local observation; results can contain private metadata.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L671).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_file_discovery.py:83](../tests/test_file_discovery.py#L83) · test_duplicate_names_clarify_then_select_second_locally; [tests/test_file_discovery.py:433](../tests/test_file_discovery.py#L433) · test_spoken_filename_location_and_metadata_followup_stay_local; [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response. Coverage signals inferred from test names: Repeat, Voice. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize pagination, missing result, restricted path, unsupported extensions.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Show details for the first search result.”

**Additional proposed prompts.** English “Show metadata for the second result.” · Hinglish “Pehle result ki file details dikhao.” · Hindi “पहले परिणाम की फ़ाइल जानकारी दिखाओ।” · invalid or ambiguous “Show information for a stale result.”

### 41. Get recent files · `get_recent_files`

**Category and capabilities.** filesystem / file discovery. file_discovery.

**Purpose and successful result.** Find recently modified local files, newest first.

**Implementation.** [neon/desktop/filesystem/discovery.py:443](../neon/desktop/filesystem/discovery.py#L443) · FileDiscovery.search · [tests/tool_inventory.json:1767](../tests/tool_inventory.json#L1767).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `depth` | Optional | `{"default": 5, "maximum": 8, "minimum": 0, "type": "integer"}` |  |
| `extensions` | Optional | `{"items": {"type": "string"}, "maxItems": 8, "type": "array"}` | File suffixes such as pdf or java, without a dot. |
| `file_type` | Optional | `{"anyOf": [{"enum": ["document", "spreadsheet", "presentation", "image", "audio", "video", "code", "archive"], "type": "string"}, {"type": "null"}], "default": null}` |  |
| `limit` | Optional | `{"default": 10, "maximum": 20, "minimum": 1, "type": "integer"}` |  |
| `location` | Optional | `{"default": "personal", "maxLength": 260, "type": "string"}` | Known folder, personal, or an absolute local directory supplied by the user. |
| `max_bytes` | Optional | `{"anyOf": [{"minimum": 0, "type": "integer"}, {"type": "null"}], "default": null}` |  |
| `min_bytes` | Optional | `{"anyOf": [{"minimum": 0, "type": "integer"}, {"type": "null"}], "default": null}` |  |
| `modified_after` | Optional | `{"anyOf": [{"pattern": "^\\d{4}-\\d{2}-\\d{2}$", "type": "string"}, {"type": "null"}], "default": null}` | Inclusive local date, YYYY-MM-DD. |
| `modified_before` | Optional | `{"anyOf": [{"pattern": "^\\d{4}-\\d{2}-\\d{2}$", "type": "string"}, {"type": "null"}], "default": null}` | Exclusive local date, YYYY-MM-DD. |
| `next_page` | Optional | `{"default": false, "type": "boolean"}` | Continue the same recent local search. Supply no other arguments. |
| `offset` | Optional | `{"default": 0, "maximum": 200, "minimum": 0, "type": "integer"}` |  |
| `order` | Optional | `{"default": "relevance", "enum": ["relevance", "newest", "name"], "type": "string"}` |  |
| `query` | Optional | `{"anyOf": [{"maxLength": 120, "minLength": 1, "type": "string"}, {"type": "null"}], "default": null}` |  |
| `scope_folder` | Optional | `{"anyOf": [{"maxLength": 100, "minLength": 1, "type": "string"}, {"type": "null"}], "default": null}` | Literal name of an enclosing folder the user named. |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag true. [neon/desktop/filesystem/discovery.py:547](../neon/desktop/filesystem/discovery.py#L547) · FileDiscovery.permission. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Bounded local paths and recent result context. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Search can be partial. Windows permissions, protected paths and unsupported formats can prevent traversal/opening. Open delegates to Windows. Local observation; results can contain private metadata.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L672).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_file_discovery.py:269](../tests/test_file_discovery.py#L269) · test_recent_files_and_followup_next_page_reuse_local_filters; [tests/test_file_discovery.py:373](../tests/test_file_discovery.py#L373) · test_latest_named_file_cannot_open_without_a_grounded_search_target; [tests/test_file_discovery.py:385](../tests/test_file_discovery.py#L385) · test_named_latest_request_does_not_reuse_unrelated_previous_page; [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response. Coverage signals inferred from test names: none found. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize pagination, missing result, restricted path, unsupported extensions.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Show recently modified files in Documents.”

**Additional proposed prompts.** English “Find the latest modified files in Downloads.” · Hinglish “Documents mein recently modified files dikhao.” · Hindi “Documents में हाल ही में बदली फ़ाइलें दिखाओ।” · invalid or ambiguous “Find recent files on a remote computer.”

### 42. Open file · `open_file`

**Category and capabilities.** filesystem / file discovery. file_discovery.

**Purpose and successful result.** Ask Windows to open a safe document or media file selected from local results.

**Implementation.** [neon/desktop/filesystem/discovery.py:512](../neon/desktop/filesystem/discovery.py#L512) · FileDiscovery.open · [tests/tool_inventory.json:1950](../tests/tool_inventory.json#L1950).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `selection` | Optional | `{"anyOf": [{"enum": ["only", "newest"], "type": "string"}, {"type": "integer"}], "default": "only"}` | Use only for a unique target, newest when explicitly requested, or the user's one-based result number. |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/filesystem/discovery.py:547](../neon/desktop/filesystem/discovery.py#L547) · FileDiscovery.permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Bounded local paths and recent result context. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Search can be partial. Windows permissions, protected paths and unsupported formats can prevent traversal/opening. Open delegates to Windows. May change local state or save an artifact as described above.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L673).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_file_discovery.py:83](../tests/test_file_discovery.py#L83) · test_duplicate_names_clarify_then_select_second_locally; [tests/test_file_discovery.py:110](../tests/test_file_discovery.py#L110) · test_newest_file_resolves_locally_in_one_model_request; [tests/test_file_discovery.py:140](../tests/test_file_discovery.py#L140) · test_never_shell_opens_executable_scripts_or_disguised_binary; [tests/test_file_discovery.py:215](../tests/test_file_discovery.py#L215) · test_scope_and_current_selection_are_required. Coverage signals inferred from test names: Success, Invalid, Missing, Ambiguity, Denial, Cancellation, Repeat, Voice, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize pagination, missing result, restricted path, unsupported extensions.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Open the PDF I selected from the results.”

**Additional proposed prompts.** English “Open the selected test image.” · Hinglish “Selected PDF kholo.” · Hindi “चुनी हुई पीडीएफ़ खोलो।” · invalid or ambiguous “Open the selected executable.”

### 43. Open folder · `open_folder`

**Category and capabilities.** filesystem / file discovery. file_discovery.

**Purpose and successful result.** Ask Explorer to show a named local directory or selected folder result.

**Implementation.** [neon/desktop/filesystem/discovery.py:512](../neon/desktop/filesystem/discovery.py#L512) · FileDiscovery.open · [tests/tool_inventory.json:1992](../tests/tool_inventory.json#L1992).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `location` | Optional | `{"anyOf": [{"maxLength": 260, "type": "string"}, {"type": "null"}], "default": null}` | Known folder or absolute local directory from the user. For list_directory, drives lists available local drives. Otherwise select a recent folder result. |
| `selection` | Optional | `{"anyOf": [{"enum": ["only", "newest"], "type": "string"}, {"type": "integer"}], "default": "only"}` | Use only for a unique target, newest when explicitly requested, or the user's one-based result number. |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/filesystem/discovery.py:547](../neon/desktop/filesystem/discovery.py#L547) · FileDiscovery.permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Bounded local paths and recent result context. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Search can be partial. Windows permissions, protected paths and unsupported formats can prevent traversal/opening. Open delegates to Windows. May change local state or save an artifact as described above.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L674).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_file_discovery.py:123](../tests/test_file_discovery.py#L123) · test_open_downloads_and_list_results_in_one_plan; [tests/test_file_discovery.py:299](../tests/test_file_discovery.py#L299) · test_open_folder_allows_a_quoted_literal_path; [tests/test_file_discovery.py:308](../tests/test_file_discovery.py#L308) · test_open_folder_deduplicates_known_folder_and_explicit_path; [tests/test_file_discovery.py:361](../tests/test_file_discovery.py#L361) · test_multiaction_preflight_rejects_search_scope_mismatch. Coverage signals inferred from test names: Invalid, Denial, Repeat, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize pagination, missing result, restricted path, unsupported extensions.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Open Documents in Explorer.”

**Additional proposed prompts.** English “Show Downloads in Explorer.” · Hinglish “Documents ko Explorer mein kholo.” · Hindi “Documents को एक्सप्लोरर में खोलो।” · invalid or ambiguous “Open one of these two matching folders.”

### 44. Create file · `create_file`

**Category and capabilities.** filesystem / file management. file_management.

**Purpose and successful result.** Create one empty file in an explicitly requested directory.

**Implementation.** [neon/desktop/filesystem/management.py:404](../neon/desktop/filesystem/management.py#L404) · FileManagement.run · [tests/tool_inventory.json:2048](../tests/tool_inventory.json#L2048).

**Registered parameters.** Required fields are `name`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `folder_name` | Optional | `{"anyOf": [{"maxLength": 100, "type": "string"}, {"type": "null"}], "default": null}` | Exact existing destination folder name from the user, if locating it by name. |
| `location` | Optional | `{"anyOf": [{"maxLength": 260, "type": "string"}, {"type": "null"}], "default": null}` | Known folder or user's literal absolute destination directory. |
| `name` | Required | `{"maxLength": 120, "minLength": 1, "type": "string"}` |  |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/filesystem/management.py:246](../neon/desktop/filesystem/management.py#L246) · FileManagement.permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Recent result selection, local destination and filesystem access. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Mutates local files and folders. Only explicitly authorized replacement is eligible. Moves are same-volume and deletion uses the Recycle Bin. May change local state or save an artifact as described above.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L720).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_file_management.py:58](../tests/test_file_management.py#L58) · test_create_in_currently_named_location; [tests/test_file_management.py:268](../tests/test_file_management.py#L268) · test_mutation_schema_hides_local_results_and_requires_semantic_grant; [tests/test_file_management.py:469](../tests/test_file_management.py#L469) · test_can_clarify_an_extension_without_guessing_or_duplicating_file; [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response. Coverage signals inferred from test names: none found. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize stale target, existing destination, cross-volume move, deny and cancel in fixtures.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Create an empty sample.txt in Documents.”

**Additional proposed prompts.** English “Make an empty test.txt in Downloads.” · Hinglish “Documents mein khaali sample.txt banao.” · Hindi “Documents में खाली sample.txt बनाओ।” · invalid or ambiguous “Create a file with no name or destination.”

### 45. Create folder · `create_folder`

**Category and capabilities.** filesystem / file management. file_management.

**Purpose and successful result.** Create one folder in an explicitly requested directory.

**Implementation.** [neon/desktop/filesystem/management.py:404](../neon/desktop/filesystem/management.py#L404) · FileManagement.run · [tests/tool_inventory.json:2110](../tests/tool_inventory.json#L2110).

**Registered parameters.** Required fields are `name`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `folder_name` | Optional | `{"anyOf": [{"maxLength": 100, "type": "string"}, {"type": "null"}], "default": null}` | Exact existing destination folder name from the user, if locating it by name. |
| `location` | Optional | `{"anyOf": [{"maxLength": 260, "type": "string"}, {"type": "null"}], "default": null}` | Known folder or user's literal absolute destination directory. |
| `name` | Required | `{"maxLength": 120, "minLength": 1, "type": "string"}` |  |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/filesystem/management.py:246](../neon/desktop/filesystem/management.py#L246) · FileManagement.permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Recent result selection, local destination and filesystem access. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Mutates local files and folders. Only explicitly authorized replacement is eligible. Moves are same-volume and deletion uses the Recycle Bin. May change local state or save an artifact as described above.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L721).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_file_management.py:58](../tests/test_file_management.py#L58) · test_create_in_currently_named_location; [tests/test_file_management.py:83](../tests/test_file_management.py#L83) · test_invalid_or_unrequested_creation_is_denied; [tests/test_file_management.py:107](../tests/test_file_management.py#L107) · test_create_then_rename_uses_verified_result_and_clear_preview; [tests/test_file_management.py:255](../tests/test_file_management.py#L255) · test_denied_plan_does_not_dispatch_independent_later_mutation. Coverage signals inferred from test names: Invalid, Denial, Cancellation, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize stale target, existing destination, cross-volume move, deny and cancel in fixtures.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Create a folder called Samples in Documents.”

**Additional proposed prompts.** English “Make a Test folder in Downloads.” · Hinglish “Documents mein Samples folder banao.” · Hindi “Documents में Samples फ़ोल्डर बनाओ।” · invalid or ambiguous “Create an unnamed folder.”

### 46. Copy item · `copy_item`

**Category and capabilities.** filesystem / file management. file_management.

**Purpose and successful result.** Copy selected files or folders. Replacing one existing file requires typed confirmation.

**Implementation.** [neon/desktop/filesystem/management.py:404](../neon/desktop/filesystem/management.py#L404) · FileManagement.run · [tests/tool_inventory.json:2172](../tests/tool_inventory.json#L2172).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `folder_name` | Optional | `{"anyOf": [{"maxLength": 100, "type": "string"}, {"type": "null"}], "default": null}` | Exact existing destination folder name from the user, if locating it by name. |
| `location` | Optional | `{"anyOf": [{"maxLength": 260, "type": "string"}, {"type": "null"}], "default": null}` | Known folder or user's literal absolute destination directory. |
| `overwrite` | Optional | `{"default": false, "type": "boolean"}` | Set only if the user explicitly requested a file replacement. Requires typed confirmation. |
| `selection` | Optional | `{"anyOf": [{"enum": ["only", "newest", "all"], "type": "string"}, {"type": "integer"}], "default": "only"}` |  |
| `selections` | Optional | `{"items": {"type": "integer"}, "maxItems": 8, "type": "array"}` | Explicit one-based result numbers. Otherwise use selection. |
| `source_kind` | Optional | `{"anyOf": [{"enum": ["file", "folder"], "type": "string"}, {"type": "null"}], "default": null}` | Specify when the user explicitly names a file or folder as the source type. |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/filesystem/management.py:246](../neon/desktop/filesystem/management.py#L246) · FileManagement.permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Recent result selection, local destination and filesystem access. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Mutates local files and folders. Only explicitly authorized replacement is eligible. Moves are same-volume and deletion uses the Recycle Bin. May change local state or save an artifact as described above.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L722).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_file_management.py:92](../tests/test_file_management.py#L92) · test_discovery_then_copy_uses_one_model_request_and_no_confirmation; [tests/test_file_management.py:181](../tests/test_file_management.py#L181) · test_copy_collision_requires_explicit_overwrite_and_preserves_old_file; [tests/test_file_management.py:201](../tests/test_file_management.py#L201) · test_protected_descendants_block_folder_copy; [tests/test_file_management.py:214](../tests/test_file_management.py#L214) · test_folder_copy_preserves_tree_and_stops_at_existing_folder. Coverage signals inferred from test names: Denial, Approval, Cancellation, Failure, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize stale target, existing destination, cross-volume move, deny and cancel in fixtures.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Copy the selected test file to Documents.”

**Additional proposed prompts.** English “Copy this selected test folder to my stated destination.” · Hinglish “Selected test file Documents mein copy karo.” · Hindi “चुनी हुई परीक्षण फ़ाइल को Documents में कॉपी करो।” · invalid or ambiguous “Copy one of these files somewhere.”

**Proposed confirmation test.** Review the displayed target and type n to decline. In a controlled fixture, repeat for the same intended target and type y at the new prompt to approve.

**Tool-specific note.** Replacing an existing file requires an explicit request and typed confirmation.

### 47. Move item · `move_item`

**Category and capabilities.** filesystem / file management. file_management.

**Purpose and successful result.** Move selected files or folders on the same volume after typed confirmation.

**Implementation.** [neon/desktop/filesystem/management.py:404](../neon/desktop/filesystem/management.py#L404) · FileManagement.run · [tests/tool_inventory.json:2274](../tests/tool_inventory.json#L2274).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `folder_name` | Optional | `{"anyOf": [{"maxLength": 100, "type": "string"}, {"type": "null"}], "default": null}` | Exact existing destination folder name from the user, if locating it by name. |
| `location` | Optional | `{"anyOf": [{"maxLength": 260, "type": "string"}, {"type": "null"}], "default": null}` | Known folder or user's literal absolute destination directory. |
| `selection` | Optional | `{"anyOf": [{"enum": ["only", "newest", "all"], "type": "string"}, {"type": "integer"}], "default": "only"}` |  |
| `selections` | Optional | `{"items": {"type": "integer"}, "maxItems": 8, "type": "array"}` | Explicit one-based result numbers. Otherwise use selection. |
| `source_kind` | Optional | `{"anyOf": [{"enum": ["file", "folder"], "type": "string"}, {"type": "null"}], "default": null}` | Specify when the user explicitly names a file or folder as the source type. |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/filesystem/management.py:246](../neon/desktop/filesystem/management.py#L246) · FileManagement.permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Recent result selection, local destination and filesystem access. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Mutates local files and folders. Only explicitly authorized replacement is eligible. Moves are same-volume and deletion uses the Recycle Bin. May change local state or save an artifact as described above.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L723).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_file_management.py:127](../tests/test_file_management.py#L127) · test_named_destination_moves_explicit_pdf_group; [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response. Coverage signals inferred from test names: none found. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize stale target, existing destination, cross-volume move, deny and cancel in fixtures.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Move the selected disposable file to Documents.”

**Additional proposed prompts.** English “Move this selected test file within the same drive.” · Hinglish “Selected test file Documents mein move karo.” · Hindi “चुनी हुई परीक्षण फ़ाइल को Documents में ले जाओ।” · invalid or ambiguous “Move the file to a different drive.”

**Proposed confirmation test.** Review the displayed target and type n to decline. In a controlled fixture, repeat for the same intended target and type y at the new prompt to approve.

**Tool-specific note.** The runtime requires typed confirmation, even though the nominal registration is low_risk.

### 48. Rename item · `rename_item`

**Category and capabilities.** filesystem / file management. file_management.

**Purpose and successful result.** Rename one selected file or folder after typed confirmation.

**Implementation.** [neon/desktop/filesystem/management.py:404](../neon/desktop/filesystem/management.py#L404) · FileManagement.run · [tests/tool_inventory.json:2370](../tests/tool_inventory.json#L2370).

**Registered parameters.** Required fields are `new_name`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `new_name` | Required | `{"maxLength": 120, "minLength": 1, "type": "string"}` | The complete requested new name including any extension. |
| `selection` | Optional | `{"anyOf": [{"enum": ["only", "newest", "all"], "type": "string"}, {"type": "integer"}], "default": "only"}` |  |
| `selections` | Optional | `{"items": {"type": "integer"}, "maxItems": 8, "type": "array"}` | Explicit one-based result numbers. Otherwise use selection. |
| `source_kind` | Optional | `{"anyOf": [{"enum": ["file", "folder"], "type": "string"}, {"type": "null"}], "default": null}` | Specify when the user explicitly names a file or folder as the source type. |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/filesystem/management.py:246](../neon/desktop/filesystem/management.py#L246) · FileManagement.permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Recent result selection, local destination and filesystem access. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Mutates local files and folders. Only explicitly authorized replacement is eligible. Moves are same-volume and deletion uses the Recycle Bin. May change local state or save an artifact as described above.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L724).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_file_management.py:107](../tests/test_file_management.py#L107) · test_create_then_rename_uses_verified_result_and_clear_preview; [tests/test_file_management.py:229](../tests/test_file_management.py#L229) · test_cancel_after_confirmation_leaves_source_intact; [tests/test_file_management.py:350](../tests/test_file_management.py#L350) · test_result_type_must_match_the_requested_folder; [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response. Coverage signals inferred from test names: Approval, Cancellation. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize stale target, existing destination, cross-volume move, deny and cancel in fixtures.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Rename the selected file to sample.txt.”

**Additional proposed prompts.** English “Rename the selected folder to Test Archive.” · Hinglish “Selected file ka naam sample.txt karo.” · Hindi “चुनी हुई फ़ाइल का नाम sample.txt रखो।” · invalid or ambiguous “Give the selected file a better name.”

**Proposed confirmation test.** Review the displayed target and type n to decline. In a controlled fixture, repeat for the same intended target and type y at the new prompt to approve.

**Tool-specific note.** The runtime requires typed confirmation, even though the nominal registration is low_risk.

### 49. Delete item · `delete_item`

**Category and capabilities.** filesystem / file management. file_management.

**Purpose and successful result.** Send selected files or folders to the Windows Recycle Bin after typed confirmation.

**Implementation.** [neon/desktop/filesystem/management.py:404](../neon/desktop/filesystem/management.py#L404) · FileManagement.run · [tests/tool_inventory.json:2448](../tests/tool_inventory.json#L2448).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `selection` | Optional | `{"anyOf": [{"enum": ["only", "newest", "all"], "type": "string"}, {"type": "integer"}], "default": "only"}` |  |
| `selections` | Optional | `{"items": {"type": "integer"}, "maxItems": 8, "type": "array"}` | Explicit one-based result numbers. Otherwise use selection. |
| `source_kind` | Optional | `{"anyOf": [{"enum": ["file", "folder"], "type": "string"}, {"type": "null"}], "default": null}` | Specify when the user explicitly names a file or folder as the source type. |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/filesystem/management.py:246](../neon/desktop/filesystem/management.py#L246) · FileManagement.permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Recent result selection, local destination and filesystem access. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Mutates local files and folders. Only explicitly authorized replacement is eligible. Moves are same-volume and deletion uses the Recycle Bin. May change local state or save an artifact as described above.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L725).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_file_management.py:146](../tests/test_file_management.py#L146) · test_recycle_requires_confirmation_and_never_unlinks_directly; [tests/test_file_management.py:163](../tests/test_file_management.py#L163) · test_voice_defers_sensitive_mutation_with_local_preview; [tests/test_file_management.py:255](../tests/test_file_management.py#L255) · test_denied_plan_does_not_dispatch_independent_later_mutation; [tests/test_file_management.py:268](../tests/test_file_management.py#L268) · test_mutation_schema_hides_local_results_and_requires_semantic_grant. Coverage signals inferred from test names: Denial, Approval, Voice, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize stale target, existing destination, cross-volume move, deny and cancel in fixtures.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Send the selected disposable file to the Recycle Bin.”

**Additional proposed prompts.** English “Recycle the selected test folder after asking me.” · Hinglish “Selected test file Recycle Bin mein bhejo.” · Hindi “चुनी हुई परीक्षण फ़ाइल रीसायकल बिन में भेजो।” · invalid or ambiguous “Delete a file without identifying it.”

**Proposed confirmation test.** Review the displayed target and type n to decline. In a controlled fixture, repeat for the same intended target and type y at the new prompt to approve.

**Tool-specific note.** The runtime requires typed confirmation, even though the nominal registration is low_risk. Deletion sends eligible items to the Recycle Bin.

### 50. Get cursor position · `get_cursor_position`

**Category and capabilities.** input / input / clipboard. mouse.

**Purpose and successful result.** Read the cursor position in physical pixels.

**Implementation.** [neon/desktop/input/controls.py:453](../neon/desktop/input/controls.py#L453) · run_input · [tests/tool_inventory.json:2516](../tests/tool_inventory.json#L2516).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| None | — | — | Empty object |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/input/controls.py:479](../neon/desktop/input/controls.py#L479) · input_permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive Windows desktop, target-aware native input and clipboard. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Input is restricted to supported operations and validated foreground controls. Clipboard may contain sensitive data and changing it affects other apps. May change local state or save an artifact as described above.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_input_controls.py:242](../tests/test_input_controls.py#L242) · test_natural_question_can_read_cursor; [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response. Coverage signals inferred from test names: none found. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize foreground drift, supported Notepad or Calculator, typed-only clipboard read, clipboard contention.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Where is the mouse pointer?”

**Additional proposed prompts.** English “Show the pointer's physical screen coordinates.” · Hinglish “Mouse pointer kahan hai?” · Hindi “माउस पॉइंटर कहाँ है?” · invalid or ambiguous “Move the mouse rather than reading its position.”

### 51. Get screen dimensions · `get_screen_dimensions`

**Category and capabilities.** input / input / clipboard. mouse.

**Purpose and successful result.** Read connected monitor bounds, including negative coordinates.

**Implementation.** [neon/desktop/input/controls.py:453](../neon/desktop/input/controls.py#L453) · run_input · [tests/tool_inventory.json:2540](../tests/tool_inventory.json#L2540).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| None | — | — | Empty object |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/input/controls.py:479](../neon/desktop/input/controls.py#L479) · input_permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive Windows desktop, target-aware native input and clipboard. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Input is restricted to supported operations and validated foreground controls. Clipboard may contain sensitive data and changing it affects other apps. May change local state or save an artifact as described above.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_input_controls.py:11](../tests/test_input_controls.py#L11) · test_physical_monitors_and_negative_coordinates; [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response. Coverage signals inferred from test names: none found. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize foreground drift, supported Notepad or Calculator, typed-only clipboard read, clipboard contention.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Show the monitor bounds.”

**Additional proposed prompts.** English “How large is each connected monitor?” · Hinglish “Monitors ke bounds dikhao.” · Hindi “मॉनिटर की सीमाएँ दिखाओ।” · invalid or ambiguous “Change the monitor resolution.”

### 52. Move cursor · `move_cursor`

**Category and capabilities.** input / input / clipboard. mouse.

**Purpose and successful result.** Move the cursor to explicit coordinates in the active Notepad editor.

**Implementation.** [neon/desktop/input/controls.py:453](../neon/desktop/input/controls.py#L453) · run_input · [tests/tool_inventory.json:2564](../tests/tool_inventory.json#L2564).

**Registered parameters.** Required fields are `x`, `y`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `application` | Optional | `{"anyOf": [{"enum": ["notepad", "calculator"], "type": "string"}, {"type": "null"}], "default": null}` | Specify the intended app when named or opened in the current plan. |
| `x` | Required | `{"maximum": 100000, "minimum": -100000, "type": "integer"}` |  |
| `y` | Required | `{"maximum": 100000, "minimum": -100000, "type": "integer"}` |  |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/input/controls.py:479](../neon/desktop/input/controls.py#L479) · input_permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive Windows desktop, target-aware native input and clipboard. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Input is restricted to supported operations and validated foreground controls. Clipboard may contain sensitive data and changing it affects other apps. May change local state or save an artifact as described above.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_input_controls.py:11](../tests/test_input_controls.py#L11) · test_physical_monitors_and_negative_coordinates; [tests/test_input_controls.py:24](../tests/test_input_controls.py#L24) · test_invalid_boundary_or_monitor_gap; [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response. Coverage signals inferred from test names: Invalid. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize foreground drift, supported Notepad or Calculator, typed-only clipboard read, clipboard contention.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Move the pointer to (300, 250) in Notepad.”

**Additional proposed prompts.** English “Place the cursor at (400, 300) inside Notepad.” · Hinglish “Notepad mein pointer (300, 250) par le jao.” · Hindi “नोटपैड में पॉइंटर (300, 250) पर ले जाओ।” · invalid or ambiguous “Move the cursor to an unspecified point.”

### 53. Click mouse · `click_mouse`

**Category and capabilities.** input / input / clipboard. mouse.

**Purpose and successful result.** Left-click, right-click or double-click at the cursor or explicit coordinates in Notepad.

**Implementation.** [neon/desktop/input/controls.py:453](../neon/desktop/input/controls.py#L453) · run_input · [tests/tool_inventory.json:2622](../tests/tool_inventory.json#L2622).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `application` | Optional | `{"anyOf": [{"enum": ["notepad", "calculator"], "type": "string"}, {"type": "null"}], "default": null}` | Specify the intended app when named or opened in the current plan. |
| `button` | Optional | `{"default": "left", "enum": ["left", "right", "double"], "type": "string"}` |  |
| `x` | Optional | `{"anyOf": [{"maximum": 100000, "minimum": -100000, "type": "integer"}, {"type": "null"}], "default": null}` |  |
| `y` | Optional | `{"anyOf": [{"maximum": 100000, "minimum": -100000, "type": "integer"}, {"type": "null"}], "default": null}` |  |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/input/controls.py:479](../neon/desktop/input/controls.py#L479) · input_permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive Windows desktop, target-aware native input and clipboard. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Input is restricted to supported operations and validated foreground controls. Clipboard may contain sensitive data and changing it affects other apps. May change local state or save an artifact as described above.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_input_controls.py:150](../tests/test_input_controls.py#L150) · test_shortcut_right_click_double_click_and_horizontal_scroll; [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response. Coverage signals inferred from test names: none found. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize foreground drift, supported Notepad or Calculator, typed-only clipboard read, clipboard contention.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Click at (300, 250) in Notepad.”

**Additional proposed prompts.** English “Double-click at (400, 300) in Notepad.” · Hinglish “Notepad mein (300, 250) par click karo.” · Hindi “नोटपैड में (300, 250) पर क्लिक करो।” · invalid or ambiguous “Click in an unsupported app.”

### 54. Scroll mouse · `scroll_mouse`

**Category and capabilities.** input / input / clipboard. mouse.

**Purpose and successful result.** Scroll vertically or horizontally over the active Notepad editor.

**Implementation.** [neon/desktop/input/controls.py:453](../neon/desktop/input/controls.py#L453) · run_input · [tests/tool_inventory.json:2702](../tests/tool_inventory.json#L2702).

**Registered parameters.** Required fields are `direction`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `application` | Optional | `{"anyOf": [{"enum": ["notepad", "calculator"], "type": "string"}, {"type": "null"}], "default": null}` | Specify the intended app when named or opened in the current plan. |
| `direction` | Required | `{"enum": ["up", "down", "left", "right"], "type": "string"}` |  |
| `steps` | Optional | `{"default": 1, "maximum": 10, "minimum": 1, "type": "integer"}` |  |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/input/controls.py:479](../neon/desktop/input/controls.py#L479) · input_permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive Windows desktop, target-aware native input and clipboard. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Input is restricted to supported operations and validated foreground controls. Clipboard may contain sensitive data and changing it affects other apps. May change local state or save an artifact as described above.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_input_controls.py:150](../tests/test_input_controls.py#L150) · test_shortcut_right_click_double_click_and_horizontal_scroll; [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response. Coverage signals inferred from test names: none found. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize foreground drift, supported Notepad or Calculator, typed-only clipboard read, clipboard contention.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Scroll down in the active Notepad editor.”

**Additional proposed prompts.** English “Scroll up in Notepad.” · Hinglish “Notepad mein neeche scroll karo.” · Hindi “नोटपैड में नीचे स्क्रॉल करो।” · invalid or ambiguous “Scroll an unspecified app.”

### 55. Drag mouse · `drag_mouse`

**Category and capabilities.** input / input / clipboard. mouse.

**Purpose and successful result.** Drag between explicit points within the active Notepad editor.

**Implementation.** [neon/desktop/input/controls.py:453](../neon/desktop/input/controls.py#L453) · run_input · [tests/tool_inventory.json:2764](../tests/tool_inventory.json#L2764).

**Registered parameters.** Required fields are `x`, `y`, `end_x`, `end_y`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `application` | Optional | `{"anyOf": [{"enum": ["notepad", "calculator"], "type": "string"}, {"type": "null"}], "default": null}` | Specify the intended app when named or opened in the current plan. |
| `end_x` | Required | `{"maximum": 100000, "minimum": -100000, "type": "integer"}` |  |
| `end_y` | Required | `{"maximum": 100000, "minimum": -100000, "type": "integer"}` |  |
| `x` | Required | `{"maximum": 100000, "minimum": -100000, "type": "integer"}` |  |
| `y` | Required | `{"maximum": 100000, "minimum": -100000, "type": "integer"}` |  |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/input/controls.py:479](../neon/desktop/input/controls.py#L479) · input_permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive Windows desktop, target-aware native input and clipboard. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Input is restricted to supported operations and validated foreground controls. Clipboard may contain sensitive data and changing it affects other apps. May change local state or save an artifact as described above.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_input_controls.py:106](../tests/test_input_controls.py#L106) · test_drag_cancellation_releases_mouse; [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response. Coverage signals inferred from test names: Cancellation. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize foreground drift, supported Notepad or Calculator, typed-only clipboard read, clipboard contention.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Drag from (300, 250) to (350, 250) inside Notepad.”

**Additional proposed prompts.** English “Drag within Notepad from (400, 300) to (450, 300).” · Hinglish “Notepad mein (300, 250) se (350, 250) tak drag karo.” · Hindi “नोटपैड में (300, 250) से (350, 250) तक खींचो।” · invalid or ambiguous “Drag to an unspecified destination.”

### 56. Type text · `type_text`

**Category and capabilities.** input / input / clipboard. writing.

**Purpose and successful result.** Insert literal or explicitly requested generated Unicode text into the verified Notepad editor.

**Implementation.** [neon/desktop/input/controls.py:453](../neon/desktop/input/controls.py#L453) · run_input · [tests/tool_inventory.json:2836](../tests/tool_inventory.json#L2836).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `application` | Optional | `{"anyOf": [{"enum": ["notepad", "calculator"], "type": "string"}, {"type": "null"}], "default": null}` | Specify the intended app when named or opened in the current plan. |
| `brief` | Optional | `{"anyOf": [{"maxLength": 180, "minLength": 1, "type": "string"}, {"type": "null"}], "default": null}` | For generated writing, the exact topic or requested document from the user. |
| `source` | Optional | `{"default": "literal", "enum": ["literal", "generated"], "type": "string"}` |  |
| `text` | Optional | `{"anyOf": [{"maxLength": 2400, "minLength": 1, "type": "string"}, {"type": "null"}], "default": null}` | Exact text to insert, or omit it when the user's writing request needs clarification. |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/input/controls.py:479](../neon/desktop/input/controls.py#L479) · input_permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive Windows desktop, target-aware native input and clipboard. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Input is restricted to supported operations and validated foreground controls. Clipboard may contain sensitive data and changing it affects other apps. May change local state or save an artifact as described above.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_input_controls.py:32](../tests/test_input_controls.py#L32) · test_unicode_typing_and_shortcuts_one_plan; [tests/test_input_controls.py:88](../tests/test_input_controls.py#L88) · test_focus_changes_mid_typing_and_blocks_remaining_actions; [tests/test_input_controls.py:169](../tests/test_input_controls.py#L169) · test_open_then_type_pins_verified_launch; [tests/test_input_controls.py:184](../tests/test_input_controls.py#L184) · test_context_can_supply_prior_user_text. Coverage signals inferred from test names: Missing, Cancellation, Failure, Repeat, Voice, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize foreground drift, supported Notepad or Calculator, typed-only clipboard read, clipboard contention.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Type 'sample text' in Notepad.”

**Additional proposed prompts.** English “Write 'hello' in the verified Notepad editor.” · Hinglish “Notepad mein 'sample text' type karo.” · Hindi “नोटपैड में 'sample text' टाइप करो।” · invalid or ambiguous “Type in an unsupported editor.”

### 57. Enter calculation · `enter_calculation`

**Category and capabilities.** input / input / clipboard. writing.

**Purpose and successful result.** Enter the requested arithmetic into Calculator with digits, decimal points and + - * /. Include final = only when calculation of the result is requested.

**Implementation.** [neon/desktop/input/controls.py:453](../neon/desktop/input/controls.py#L453) · run_input · [tests/tool_inventory.json:2917](../tests/tool_inventory.json#L2917).

**Registered parameters.** Required fields are `expression`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `application` | Optional | `{"anyOf": [{"enum": ["notepad", "calculator"], "type": "string"}, {"type": "null"}], "default": null}` | Specify the intended app when named or opened in the current plan. |
| `expression` | Required | `{"maxLength": 40, "minLength": 1, "pattern": "^[0-9.+*/=-]+$", "type": "string"}` |  |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/input/controls.py:479](../neon/desktop/input/controls.py#L479) · input_permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive Windows desktop, target-aware native input and clipboard. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Input is restricted to supported operations and validated foreground controls. Clipboard may contain sensitive data and changing it affects other apps. May change local state or save an artifact as described above.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_input_controls.py:161](../tests/test_input_controls.py#L161) · test_calculator_expression; [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response. Coverage signals inferred from test names: none found. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize foreground drift, supported Notepad or Calculator, typed-only clipboard read, clipboard contention.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Calculate 2+3 in Calculator.”

**Additional proposed prompts.** English “Enter 12 divided by 3 in Calculator and show the result.” · Hinglish “Calculator mein 2+3 calculate karo.” · Hindi “कैलकुलेटर में 2+3 का परिणाम निकालो।” · invalid or ambiguous “Enter unsupported calculator input.”

### 58. Press key · `press_key`

**Category and capabilities.** input / input / clipboard. writing.

**Purpose and successful result.** Press a supported editing key or Calculator digit/operator.

**Implementation.** [neon/desktop/input/controls.py:453](../neon/desktop/input/controls.py#L453) · run_input · [tests/tool_inventory.json:2969](../tests/tool_inventory.json#L2969).

**Registered parameters.** Required fields are `key`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `application` | Optional | `{"anyOf": [{"enum": ["notepad", "calculator"], "type": "string"}, {"type": "null"}], "default": null}` | Specify the intended app when named or opened in the current plan. |
| `count` | Optional | `{"default": 1, "maximum": 10, "minimum": 1, "type": "integer"}` |  |
| `key` | Required | `{"enum": ["enter", "backspace", "space", "home", "end", "left", "up", "right", "down", "delete", "add", "subtract", "multiply", "divide", "decimal", "equals", "0", "1", "2", "3", "4", "5", "6", "7", "8", "9"], "type": "string"}` |  |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/input/controls.py:479](../neon/desktop/input/controls.py#L479) · input_permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive Windows desktop, target-aware native input and clipboard. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Input is restricted to supported operations and validated foreground controls. Clipboard may contain sensitive data and changing it affects other apps. May change local state or save an artifact as described above.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_input_controls.py:75](../tests/test_input_controls.py#L75) · test_foreground_changes_during_generation; [tests/test_input_controls.py:88](../tests/test_input_controls.py#L88) · test_focus_changes_mid_typing_and_blocks_remaining_actions; [tests/test_input_controls.py:133](../tests/test_input_controls.py#L133) · test_protected_or_unauthorized_input; [tests/test_input_controls.py:193](../tests/test_input_controls.py#L193) · test_literal_text_cannot_authorize_another_keypress. Coverage signals inferred from test names: none found. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize foreground drift, supported Notepad or Calculator, typed-only clipboard read, clipboard contention.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Press Enter in Notepad.”

**Additional proposed prompts.** English “Press Backspace once in Notepad.” · Hinglish “Notepad mein Enter dabao.” · Hindi “नोटपैड में एंटर दबाओ।” · invalid or ambiguous “Press an unspecified key.”

**Tool-specific note.** Use the exact allowed key list and target schema. Calculator and Notepad have different key semantics.

### 59. Keyboard shortcut · `keyboard_shortcut`

**Category and capabilities.** input / input / clipboard. clipboard, writing.

**Purpose and successful result.** Use the Notepad shortcut for select all, copy, or paste.

**Implementation.** [neon/desktop/input/controls.py:453](../neon/desktop/input/controls.py#L453) · run_input · [tests/tool_inventory.json:3054](../tests/tool_inventory.json#L3054).

**Registered parameters.** Required fields are `shortcut`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `application` | Optional | `{"anyOf": [{"enum": ["notepad", "calculator"], "type": "string"}, {"type": "null"}], "default": null}` | Specify the intended app when named or opened in the current plan. |
| `shortcut` | Required | `{"enum": ["select_all", "copy", "paste"], "type": "string"}` |  |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/input/controls.py:479](../neon/desktop/input/controls.py#L479) · input_permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive Windows desktop, target-aware native input and clipboard. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Input is restricted to supported operations and validated foreground controls. Clipboard may contain sensitive data and changing it affects other apps. May change local state or save an artifact as described above.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_input_controls.py:32](../tests/test_input_controls.py#L32) · test_unicode_typing_and_shortcuts_one_plan; [tests/test_input_controls.py:124](../tests/test_input_controls.py#L124) · test_partial_shortcut_releases_keys; [tests/test_input_controls.py:271](../tests/test_input_controls.py#L271) · test_readiness_does_not_wait_through_foreground_change; [tests/test_input_controls.py:473](../tests/test_input_controls.py#L473) · test_uncertain_edit_never_replays_or_runs_dependent_shortcut. Coverage signals inferred from test names: Repeat, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize foreground drift, supported Notepad or Calculator, typed-only clipboard read, clipboard contention.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Select all in Notepad.”

**Additional proposed prompts.** English “Copy the selection in Notepad.” · Hinglish “Notepad mein sab select karo.” · Hindi “नोटपैड में सब चुनो।” · invalid or ambiguous “Run an arbitrary keyboard shortcut.”

### 60. Read clipboard · `read_clipboard`

**Category and capabilities.** input / input / clipboard. clipboard.

**Purpose and successful result.** Show clipboard text locally for a direct typed request.

**Implementation.** [neon/desktop/input/controls.py:453](../neon/desktop/input/controls.py#L453) · run_input · [tests/tool_inventory.json:3108](../tests/tool_inventory.json#L3108).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| None | — | — | Empty object |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/input/controls.py:479](../neon/desktop/input/controls.py#L479) · input_permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Direct typed request only; text is displayed locally.

**Failures, limitations and side effects.** Interactive Windows desktop, target-aware native input and clipboard. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Input is restricted to supported operations and validated foreground controls. Clipboard may contain sensitive data and changing it affects other apps. May change local state or save an artifact as described above.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_input_controls.py:47](../tests/test_input_controls.py#L47) · test_clipboard_display_only_and_no_conversation_history; [tests/test_input_controls.py:63](../tests/test_input_controls.py#L63) · test_clipboard_write_clear_and_voice_read_blocked; [tests/test_permission_contract.py:99](../tests/test_permission_contract.py#L99) · test_input_tools_require_valid_plan_context; [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response. Coverage signals inferred from test names: Denial, Voice, Workflow. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize foreground drift, supported Notepad or Calculator, typed-only clipboard read, clipboard contention.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Show my clipboard text here.”

**Additional proposed prompts.** English “Display my clipboard locally in this typed session.” · Hinglish “Clipboard ka text yahin dikhao.” · Hindi “क्लिपबोर्ड का टेक्स्ट यहीं दिखाओ।” · invalid or ambiguous “Read the clipboard from voice.”

**Tool-specific note.** A direct typed read displays local text. Voice requests and sending the clipboard to a provider are outside its supported path.

### 61. Set clipboard · `set_clipboard`

**Category and capabilities.** input / input / clipboard. clipboard.

**Purpose and successful result.** Replace clipboard contents with the user's literal text.

**Implementation.** [neon/desktop/input/controls.py:453](../neon/desktop/input/controls.py#L453) · run_input · [tests/tool_inventory.json:3132](../tests/tool_inventory.json#L3132).

**Registered parameters.** Required fields are `text`.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `text` | Required | `{"maxLength": 4000, "minLength": 1, "type": "string"}` |  |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/input/controls.py:479](../neon/desktop/input/controls.py#L479) · input_permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive Windows desktop, target-aware native input and clipboard. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Input is restricted to supported operations and validated foreground controls. Clipboard may contain sensitive data and changing it affects other apps. May change local state or save an artifact as described above.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_input_controls.py:63](../tests/test_input_controls.py#L63) · test_clipboard_write_clear_and_voice_read_blocked; [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response. Coverage signals inferred from test names: Denial, Voice. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize foreground drift, supported Notepad or Calculator, typed-only clipboard read, clipboard contention.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Set the clipboard to 'sample text'.”

**Additional proposed prompts.** English “Replace the clipboard with the literal text 'hello'.” · Hinglish “Clipboard mein 'sample text' rakho.” · Hindi “क्लिपबोर्ड में 'sample text' रखो।” · invalid or ambiguous “Set the clipboard without text.”

### 62. Clear clipboard · `clear_clipboard`

**Category and capabilities.** input / input / clipboard. clipboard.

**Purpose and successful result.** Empty the Windows clipboard.

**Implementation.** [neon/desktop/input/controls.py:453](../neon/desktop/input/controls.py#L453) · run_input · [tests/tool_inventory.json:3166](../tests/tool_inventory.json#L3166).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| None | — | — | Empty object |

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/input/controls.py:479](../neon/desktop/input/controls.py#L479) · input_permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Interactive Windows desktop, target-aware native input and clipboard. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Input is restricted to supported operations and validated foreground controls. Clipboard may contain sensitive data and changing it affects other apps. May change local state or save an artifact as described above.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_input_controls.py:63](../tests/test_input_controls.py#L63) · test_clipboard_write_clear_and_voice_read_blocked; [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response. Coverage signals inferred from test names: Denial, Voice. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize foreground drift, supported Notepad or Calculator, typed-only clipboard read, clipboard contention.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Clear my clipboard.”

**Additional proposed prompts.** English “Empty the Windows clipboard.” · Hinglish “Clipboard clear karo.” · Hindi “क्लिपबोर्ड खाली करो।” · invalid or ambiguous “Clear someone else's clipboard.”

### 63. Capture screenshot · `capture_screenshot`

**Category and capabilities.** desktop / screenshots. windows.

**Purpose and successful result.** Save a local screenshot of the primary screen, all monitors, a numbered monitor, the foreground window, or a physical-pixel region.

**Implementation.** [neon/desktop/screenshots.py:240](../neon/desktop/screenshots.py#L240) · ScreenshotService.capture · [tests/tool_inventory.json:3190](../tests/tool_inventory.json#L3190).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| `application` | Optional | `{"anyOf": [{"maxLength": 80, "minLength": 1, "type": "string"}, {"type": "null"}], "default": null}` | Exact named app for a window capture. Omit for the active window. |
| `monitor` | Optional | `{"anyOf": [{"maximum": 32, "minimum": 1, "type": "integer"}, {"type": "null"}], "default": null}` | One-based monitor number, primary first. |
| `region` | Optional | `{"anyOf": [{"$ref": "#/$defs/Region"}, {"type": "null"}], "default": null}` |  |
| `target` | Optional | `{"default": "primary", "enum": ["primary", "all", "monitor", "window", "region"], "type": "string"}` |  |

Nested schema definitions `{"Region": {"additionalProperties": false, "properties": {"height": {"exclusiveMinimum": 0, "maximum": 32768, "title": "Height", "type": "integer"}, "width": {"exclusiveMinimum": 0, "maximum": 32768, "title": "Width", "type": "integer"}, "x": {"maximum": 32767, "minimum": -32768, "title": "X", "type": "integer"}, "y": {"maximum": 32767, "minimum": -32768, "title": "Y", "type": "integer"}}, "required": ["x", "y", "width", "height"], "title": "Region", "type": "object"}}`.

Additional properties `false`.

**Permission and authorization.** `low_risk`. Request-evidence flag true. [neon/desktop/screenshots.py:125](../neon/desktop/screenshots.py#L125) · screenshot_permission. Typed approval when effective level requires it; use y to approve or n to decline.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Windows screen capture and writable local screenshot directory. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Captures visible content, which can be sensitive. Scope and request must match. Inspect saved files and sharing separately. May change local state or save an artifact as described above.

**Existing documentation.** No exact-name README entry.

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79) · test_agent_executes_three_system_tools_from_one_response. Coverage signals inferred from test names: none found. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize primary, multi-monitor, region mismatch, output write error.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “Save a local screenshot of my primary screen.”

**Additional proposed prompts.** English “Save a local screenshot of all monitors.” · Hinglish “Primary screen ka local screenshot save karo.” · Hindi “मुख्य स्क्रीन का स्क्रीनशॉट स्थानीय रूप से सेव करो।” · invalid or ambiguous “Capture an unspecified area of a second monitor.”

**Tool-specific note.** A screenshot success saves a local file. It does not establish that the desired content was visible.

### 64. Get desktop capabilities · `get_desktop_capabilities`

**Category and capabilities.** desktop / capability probe. system.

**Purpose and successful result.** Detect which desktop capabilities NEON can use on this host. Report current Windows compatibility, input desktop access, prerequisites, and implemented or planned features.

**Implementation.** [neon/desktop/capabilities.py:27](../neon/desktop/capabilities.py#L27) · get_desktop_capabilities · [tests/tool_inventory.json:3307](../tests/tool_inventory.json#L3307).

**Registered parameters.** Required fields are none.

| Argument | Presence | Type, default and constraints | Usage |
| --- | --- | --- | --- |
| None | — | — | Empty object |

Additional properties `false`.

**Permission and authorization.** `read_only`. Request-evidence flag false. Static permission policy. No routine confirmation at the registered level.

**Modes.** Typed and eligible voice agent turns. A protected voice request returns a typed-confirmation requirement, so repeat it in the terminal. Tool-free voice excludes calls.

**Failures, limitations and side effects.** Windows platform and native feature probes. Invalid schema, unavailable targets or prerequisites, and rejected permissions may stop execution. Availability is host-specific and reflects current prerequisites. Local observation; results can contain private metadata.

**Existing documentation.** [README exact mention](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L426).

**Tests.** Shared mocked dispatch contract covers valid dispatch, unexpected arguments and pre-dispatch cancellation for this registration. It checks missing evidence for guarded tools, typed approval and voice deferral for static confirm tools, and duplicate attempts for registered mutable levels. Domain cases follow. [tests/test_application_tools.py:195](../tests/test_application_tools.py#L195) · test_capabilities_reflect_discovery_and_observed_launch; [tests/test_conversation_context.py:155](../tests/test_conversation_context.py#L155) · test_large_tool_projection_keeps_all_statuses_and_reasons_and_leaves_original_intact; [tests/test_file_discovery.py:61](../tests/test_file_discovery.py#L61) · test_pagination_and_bounded_inaccessible_scope; [tests/test_output_controls.py:452](../tests/test_output_controls.py#L452) · test_capabilities_report_observed_output_support. Coverage signals inferred from test names: none found. These signals do not establish individual assertions. Missing required fields, ambiguity, rejected confirmation, handler failure and workflow-specific behavior remain UNVERIFIED unless asserted by the cited domain cases. Prioritize missing dependencies or interactive desktop.

**Manual validation.** UNVERIFIED. No linked case-level Windows result for this record.

**Proposed English prompt.** “What desktop controls are available on this computer?”

**Additional proposed prompts.** English “Which desktop features does this host support?” · Hinglish “Is computer par kaun se desktop controls available hain?” · Hindi “इस कंप्यूटर पर कौन से डेस्कटॉप नियंत्रण उपलब्ध हैं?” · invalid or ambiguous “Turn all planned desktop features on.”

## Category distribution and validation priorities

Registry categories total desktop 23, filesystem 13, input 13, power 3, system 12. The user-facing domains below partition the same 64 registrations.

| Domain | Count | Registered tools | Dependencies | Limits and behavior | Manual coverage and docs |
| --- | --- | --- | --- | --- | --- |
| monitoring | 9 | get_local_time, get_battery_status, get_memory_usage, get_cpu_usage, get_disk_usage, get_system_uptime, list_process_usage, get_network_status, get_hardware_temperatures | Local clock, psutil and Windows data sources | Readings are host snapshots. Some sensors and battery details can be null or unsupported. | missing sensors, no battery, partial process readings; consolidate in manual and command reference |
| power / diagnostics | 6 | lock_workstation, request_power_action, list_power_plans, get_active_power_plan, set_power_plan, run_terminal_diagnostic | Windows power APIs and fixed read-only diagnostic | Disruptive actions need review where protected. OS policy and hardware can refuse a power change. Terminal scope is fixed. | mock shutdown/restart, reject closeout, unsupported power state, fixed diagnostics; consolidate in manual and command reference |
| applications | 3 | list_installed_apps, find_application, launch_application | Interactive Windows catalogue and native activation | Different catalog entries can share a name. Use a uniquely resolved trusted application. Launch can start a process or foreground an existing app. | explicit launch, duplicate name, stale selection, unavailable app; consolidate in manual and command reference |
| windows | 9 | list_running_apps, list_open_windows, get_active_window, focus_window, minimize_window, maximize_window, restore_window, close_window, show_desktop | Interactive desktop and eligible native window handles | Target a discoverable window; same-process, stale or elevated targets can be unavailable. Close can affect unsaved work. | two same-app windows, refused focus, stale handle, close rejection; consolidate in manual and command reference |
| audio / brightness | 9 | get_volume, set_volume, adjust_volume, get_mute_status, mute_audio, unmute_audio, get_brightness, set_brightness, adjust_brightness | Windows endpoint audio and supported monitor controls | Targets default playback or a selected compatible display. Settings affect the current user/device and may be limited by hardware. | endpoint unavailable, bounds, multiple monitors, brightness floor; consolidate in manual and command reference |
| file discovery | 7 | search_files, search_folders, list_directory, get_file_info, get_recent_files, open_file, open_folder | Bounded local paths and recent result context | Search can be partial. Windows permissions, protected paths and unsupported formats can prevent traversal/opening. Open delegates to Windows. | pagination, missing result, restricted path, unsupported extensions; consolidate in manual and command reference |
| file management | 6 | create_file, create_folder, copy_item, move_item, rename_item, delete_item | Recent result selection, local destination and filesystem access | Mutates local files and folders. Only explicitly authorized replacement is eligible. Moves are same-volume and deletion uses the Recycle Bin. | stale target, existing destination, cross-volume move, deny and cancel in fixtures; consolidate in manual and command reference |
| input / clipboard | 13 | get_cursor_position, get_screen_dimensions, move_cursor, click_mouse, scroll_mouse, drag_mouse, type_text, enter_calculation, press_key, keyboard_shortcut, read_clipboard, set_clipboard, clear_clipboard | Interactive Windows desktop, target-aware native input and clipboard | Input is restricted to supported operations and validated foreground controls. Clipboard may contain sensitive data and changing it affects other apps. | foreground drift, supported Notepad or Calculator, typed-only clipboard read, clipboard contention; consolidate in manual and command reference |
| screenshots | 1 | capture_screenshot | Windows screen capture and writable local screenshot directory | Captures visible content, which can be sensitive. Scope and request must match. Inspect saved files and sharing separately. | primary, multi-monitor, region mismatch, output write error; consolidate in manual and command reference |
| capability probe | 1 | get_desktop_capabilities | Windows platform and native feature probes | Availability is host-specific and reflects current prerequisites. | missing dependencies or interactive desktop; consolidate in manual and command reference |

## Virtual workflows

A registered tool has one argument contract and handler. A virtual workflow validates a user goal and orchestrates one or more registered operations or a verified contextual action. Its availability depends on underlying tools and context.

### `open_application`

Find the requested application, narrow a catalogue match and launch the authorized selection. An ambiguous name produces a choice; unresolved or stale context blocks launch. The launcher determines whether typed consent is necessary.

**Inputs.** `{"additionalProperties": false, "properties": {"query": {"anyOf": [{"maxLength": 100, "minLength": 1, "type": "string"}, {"type": "null"}], "default": null, "description": "Exact application name in the current user's request, when needed for semantic interpretation.", "title": "Query"}}, "title": "OpenApplicationIntent", "type": "object"}`.

**Availability.** `{"all_of": ["find_application", "launch_application"]}`.

**Underlying policy targets.** `find_application`, `launch_application`.

**Cancellation and reporting.** The executor rechecks cancellation and state, rejects duplicate mutating attempts in a turn and returns structured results for success, denial or failure. Decline a typed prompt with n. Completed actions may remain in effect. Test and fixture evidence [tests/test_application_tools.py:210](../tests/test_application_tools.py#L210) · test_open_application_workflow_requires_registered_launch_authorizer; [tests/test_application_tools.py:460](../tests/test_application_tools.py#L460) · test_open_application_finishes_locally_from_one_provider_response; [tests/test_application_tools.py:479](../tests/test_application_tools.py#L479) · test_semantic_application_workflow_accepts_paraphrase_only_for_exact_named_catalog_app; [tests/test_application_tools.py:493](../tests/test_application_tools.py#L493) · test_semantic_application_workflow_rejects_model_selected_unmentioned_app.

**Proposed prompt.** “Open Notepad. If there are two matches, show me the choices.” Manual result UNVERIFIED.

[neon/core/agent.py:951](../neon/core/agent.py#L951) · def _open_application( · [tests/tool_inventory.json:3334](../tests/tool_inventory.json#L3334)

### `manage_window`

Resolve the intended window and requested supported action. Window reads establish the target, then the specific registered operation performs it. Multiple matches require clarification; missing or changed targets can stop the operation. Closing follows its own permission policy.

**Inputs.** `{"additionalProperties": false, "properties": {"action": {"anyOf": [{"enum": ["focus", "minimize", "maximize", "restore", "close", "desktop"], "type": "string"}, {"type": "null"}], "default": null, "title": "Action"}, "target": {"anyOf": [{"maxLength": 100, "minLength": 1, "type": "string"}, {"type": "null"}], "default": null, "description": "Exact application or window name in the current user's request.", "title": "Target"}}, "title": "ManageWindowIntent", "type": "object"}`.

**Availability.** `{"all_of": ["list_open_windows"]}`.

**Underlying policy targets.** `close_window`, `focus_window`, `list_open_windows`, `maximize_window`, `minimize_window`, `restore_window`, `show_desktop`.

**Cancellation and reporting.** The executor rechecks cancellation and state, rejects duplicate mutating attempts in a turn and returns structured results for success, denial or failure. Decline a typed prompt with n. Completed actions may remain in effect. Test and fixture evidence [tests/test_conversation_context.py:87](../tests/test_conversation_context.py#L87) · test_same_for_chrome_and_restore_that_window_keep_verified_identity; [tests/test_conversation_context.py:110](../tests/test_conversation_context.py#L110) · test_repeat_does_not_authorize_unverified_or_different_window_action; [tests/test_conversation_context.py:140](../tests/test_conversation_context.py#L140) · test_budget_cannot_bypass_pending_typed_confirmation; [tests/test_input_controls.py:261](../tests/test_input_controls.py#L261) · test_focus_then_type_binds_verified_focus_identity.

**Proposed prompt.** “Minimize my Notepad window.” Manual result UNVERIFIED.

[neon/core/agent.py:892](../neon/core/agent.py#L892) · def _manage_window( · [tests/tool_inventory.json:3384](../tests/tool_inventory.json#L3384)

### `desktop_plan`

Preflight one to four supported actions with per-action request evidence. Execute eligible actions in sequence and report the outcome of completed steps and any interruption. Policy applies per step. The runner can bring an application launch ahead of a dependent window action. Failed matching launches suppress dependent window actions. A failed file mutation can skip the remaining plan while other failures may allow unrelated steps to proceed. Earlier success can remain after a later denial or failure; re-check state before retrying.

**Inputs.** `{"$defs": {"DesktopAction": {"additionalProperties": false, "properties": {"arguments": {"additionalProperties": true, "title": "Arguments", "type": "object"}, "evidence": {"maxLength": 240, "minLength": 1, "title": "Evidence", "type": "string"}, "name": {"maxLength": 40, "minLength": 1, "title": "Name", "type": "string"}}, "required": ["name", "arguments", "evidence"], "title": "DesktopAction", "type": "object"}}, "additionalProperties": false, "properties": {"actions": {"items": {"$ref": "#/$defs/DesktopAction"}, "maxItems": 4, "minItems": 1, "title": "Actions", "type": "array"}}, "required": ["actions"], "title": "DesktopPlan", "type": "object"}`.

**Availability.** `{"any_of": ["adjust_brightness", "adjust_volume", "close_window", "copy_item", "create_file", "create_folder", "delete_item", "focus_window", "launch_application", "lock_workstation", "manage_window", "maximize_window", "minimize_window", "move_item", "mute_audio", "open_application", "open_file", "open_folder", "rename_item", "request_power_action", "restore_window", "set_brightness", "set_power_plan", "set_volume", "show_desktop", "unmute_audio"]}`.

**Underlying policy targets.** `adjust_brightness`, `adjust_volume`, `capture_screenshot`, `clear_clipboard`, `click_mouse`, `close_window`, `copy_item`, `create_file`, `create_folder`, `delete_item`, `drag_mouse`, `enter_calculation`, `find_application`, `focus_window`, `get_active_window`, `get_cursor_position`, `get_file_info`, `get_recent_files`, `get_screen_dimensions`, `keyboard_shortcut`, `launch_application`, `list_directory`, `list_open_windows`, `lock_workstation`, `maximize_window`, `minimize_window`, `move_cursor`, `move_item`, `mute_audio`, `open_file`, `open_folder`, `press_key`, `read_clipboard`, `rename_item`, `request_power_action`, `restore_window`, `scroll_mouse`, `search_files`, `search_folders`, `set_brightness`, `set_clipboard`, `set_power_plan`, `set_volume`, `show_desktop`, `type_text`, `unmute_audio`.

**Cancellation and reporting.** The executor rechecks cancellation and state, rejects duplicate mutating attempts in a turn and returns structured results for success, denial or failure. Decline a typed prompt with n. Completed actions may remain in effect. Test and fixture evidence [tests/test_chat_providers.py:153](../tests/test_chat_providers.py#L153) · test_groq_typed_turn_limits_only_unambiguous_payloads; [tests/test_gemini.py:188](../tests/test_gemini.py#L188) · test_desktop_plan_preserves_whole_number_arguments_from_gemini_struct; [tests/test_input_controls.py:411](../tests/test_input_controls.py#L411) · test_missing_content_waits_before_launch_then_uses_retained_target; [tests/test_input_controls.py:432](../tests/test_input_controls.py#L432) · test_pending_writing_cannot_authorize_bare_text_after_cancel_or_expiry.

**Proposed prompt.** “Mute playback, then minimize the selected Notepad window.” Manual result UNVERIFIED.

[neon/core/agent.py:1021](../neon/core/agent.py#L1021) · def _run_desktop_plan( · [tests/tool_inventory.json:3501](../tests/tool_inventory.json#L3501)

### `restore_previous`

Resolve a single recent verified contextual output or window action. Delegate to set_volume, set_brightness or restore_window. Missing or ambiguous recent context blocks restoration. A successful restoration updates local state through the same executor.

**Inputs.** `{"additionalProperties": false, "properties": {}, "title": "RestorePreviousIntent", "type": "object"}`.

**Availability.** `{"requires_verified_context": true}`.

**Underlying policy targets.** `restore_window`, `set_brightness`, `set_volume`.

**Cancellation and reporting.** The executor rechecks cancellation and state, rejects duplicate mutating attempts in a turn and returns structured results for success, denial or failure. Decline a typed prompt with n. Completed actions may remain in effect. Test and fixture evidence [tests/test_conversation_context.py:87](../tests/test_conversation_context.py#L87) · test_same_for_chrome_and_restore_that_window_keep_verified_identity; [tests/test_output_controls.py:525](../tests/test_output_controls.py#L525) · test_restore_uses_verified_previous_volume_and_checks_endpoint; [tests/test_output_controls.py:547](../tests/test_output_controls.py#L547) · test_output_workflows_require_registered_tool_authorizer; [tests/test_tool_registry_cache.py:103](../tests/test_tool_registry_cache.py#L103) · test_workflow_names_cannot_collide_with_registered_tools.

**Proposed prompt.** “Put the volume back where it was.” Manual result UNVERIFIED.

[neon/core/agent.py:162](../neon/core/agent.py#L162) · restore_call is not None · [tests/tool_inventory.json:3601](../tests/tool_inventory.json#L3601)

## CLI command inventory

There are 43 verified syntax groups, counting grouped alternatives once and including two startup forms. Run startup forms with the environment's Python executable. Startup defaults to typed chat. Interactive commands use the exact slash prefix shown. For grouped entries, choose one parameter such as /switch groq, /voice perf status or /voice tts volume 70. Invalid top-level input prints unknown command guidance. Voice dispatch emits usage or a bounded diagnostic error. EOF/Ctrl+C behavior is handled by the active prompt. Readiness and returned data vary by route and device.

| Syntax | Purpose and expected output | Dispatch |
| --- | --- | --- |
| `main.py -h \| --help` | Print startup argument help and exit | [main.py:93](../main.py#L93) · main |
| `main.py --voice` | Request voice startup with current settings and permissions | [main.py:93](../main.py#L93) · main |
| `/help` | Print interactive command summary | [main.py:93](../main.py#L93) · main |
| `/clear` | Clear conversation history and contextual state | [main.py:93](../main.py#L93) · main |
| `/providers` | Show registered provider/model status in routed sessions | [main.py:93](../main.py#L93) · main |
| `/model` | Show the current route and model | [main.py:93](../main.py#L93) · main |
| `/switch <gemini\|groq\|openrouter>` | Select an eligible provider; report invalid or unavailable routes | [main.py:93](../main.py#L93) · main |
| `/auto <on\|off>` | Toggle session provider fallback in routed sessions | [main.py:93](../main.py#L93) · main |
| `/status` | Show current route and fallback settings | [main.py:93](../main.py#L93) · main |
| `/tools` | List tools and registered permissions | [main.py:93](../main.py#L93) · main |
| `/exit` | Leave the session | [main.py:93](../main.py#L93) · main |
| `/voice` | Print voice usage guidance | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice start` | Start continuous voice mode with prerequisite checks | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice stop` | Return to typed mode | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice on \| off` | Enable recording diagnostics or revoke/reset voice access | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice status` | Print microphone and recording settings | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice devices` | List input devices and default status | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice test` | Run a bounded local input diagnostic | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice ask [--no-tools]` | Send one voice question; optional flag requests tool-free streaming | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice reply <on\|off>` | Change spoken reply state | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice vad <status\|on\|off>` | Show or change speech-ended capture for ask | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice pipeline <status\|stop>` | Show pipeline state or stop speech | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice perf <status\|last\|json\|summary\|reset>` | Show or clear local timing observations | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice transcribe [--seconds SECONDS]` | Capture and display one approved transcription | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice speak <TEXT>` | Speak explicitly supplied text with current settings | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice stt <status\|on\|off\|last>` | Inspect status/last result or manage cloud transcription consent | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice stt language <auto\|en\|hi\|hinglish>` | Select transcription locale policy | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice stt benchmark [MODE ...]` | Compare authorized transcription modes on one recording | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice wake <on\|off\|status\|calibrate>` | Arm, disarm, inspect or locally calibrate wake | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice wake autostart <on\|off>` | Manage persisted wake startup permission | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice wake debug [on\|off]` | Inspect or control debug scoring display | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice wake sensitivity [VALUE\|reset]` | Inspect, set or reset the 0.20–0.95 threshold | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice continuous <on\|off\|status>` | Manage follow-ups after wake turns | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice barge <on\|off\|status\|interrupt>` | Manage manual speech interruption | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice trust <on\|off\|status\|reset>` | Manage saved voice authorization | [neon/voice/cli.py:258](../neon/voice/cli.py#L258) · VoiceCommands.handle |
| `/voice tts [help]` | Show TTS subcommands | [neon/voice/tts/cli.py:72](../neon/voice/tts/cli.py#L72) · TTSCommands.handle |
| `/voice tts <on\|off\|status\|providers\|voices\|test\|stop>` | Manage synthesis, display diagnostics or play/stop samples | [neon/voice/tts/cli.py:72](../neon/voice/tts/cli.py#L72) · TTSCommands.handle |
| `/voice tts provider <edge\|sapi>` | Select online Edge or local Windows SAPI | [neon/voice/tts/cli.py:72](../neon/voice/tts/cli.py#L72) · TTSCommands.handle |
| `/voice tts language <auto\|en\|hi\|hinglish>` | Select synthesis language mode | [neon/voice/tts/cli.py:72](../neon/voice/tts/cli.py#L72) · TTSCommands.handle |
| `/voice tts voice <auto\|voice-id>` | Select an automatic or enumerated voice | [neon/voice/tts/cli.py:72](../neon/voice/tts/cli.py#L72) · TTSCommands.handle |
| `/voice tts rate <-50 to 50>` | Set whole-number speech rate adjustment | [neon/voice/tts/cli.py:72](../neon/voice/tts/cli.py#L72) · TTSCommands.handle |
| `/voice tts volume <0 to 100>` | Set whole-number synthesis volume percent | [neon/voice/tts/cli.py:72](../neon/voice/tts/cli.py#L72) · TTSCommands.handle |
| `/voice tts pitch <-50 to 50>` | Set Edge pitch adjustment in Hz | [neon/voice/tts/cli.py:72](../neon/voice/tts/cli.py#L72) · TTSCommands.handle |

## Voice capability inventory

| Capability | Status and behavior |
|---|---|
| Capture | Implemented via SoundDevice microphone capture, mono PCM 16-bit. VAD supports 8, 16, 32 and 48 kHz in voice mode. A missing device or privacy restriction can stop capture. |
| STT | Groq Whisper cloud provider, independent of the chat route. Explicit permission and a configured key are required. The auto mode leaves language selection to the provider. English and Hindi can be requested explicitly. |
| Hinglish | Implemented as a mixed-language prompt with local Devanagari-to-Roman normalization where needed. Live accuracy across speakers, devices and languages is UNVERIFIED. |
| TTS | Edge sends speech text online after authorization. Windows SAPI provides local speech where installed and available. Offline fallback is opt-in in settings; offline voice inventory depends on Windows. |
| Language and voice | en, hi, hinglish and auto are supported modes. Reply-language and voice selection can depend on transcript and explicit preferences. Playback quality and availability of individual voices remain UNVERIFIED. |
| Standby | 16 kHz local wake loading is optional in voice mode. Missing wake files disable wake standby while F8 remains available. One-shot /voice ask and separately armed wake are also implemented. |
| Follow-ups | After a completed eligible reply, voice opens a bounded follow-up window. Silence returns it to standby. Errors, route changes, disabled speech or cancellation may clear or limit continuation. |
| F8 | Voice-mode binding requests immediate listening, cancels current processing/playback where applicable and respects mute. |
| F9 | Voice-mode binding toggles microphone mute and cancels active work when muting. |
| Esc | Voice-mode binding cancels the active operation, clears application clarification and stops speech. It does not reverse completed desktop effects. |
| Typed approval | Follow the terminal prompt for protected actions. Spoken assent does not substitute for the typed confirmation path. |
| Errors | Network and provider failures surface diagnostics. Missing voice assets or unavailable playback can leave typed chat or text replies available when the rest of the session is operational. |

Voice lifecycle follows microphone/consent checks → listening → VAD or bounded capture → authorized transcription → request and optional tools → text and eligible speech → follow-up or standby. Saved trust is opt-in and scoped to voice preferences. Review trust status when changing providers or sharing a Windows profile. Use local diagnostics with synthetic phrases and keep transcripts out of shared evidence.

[Voice dispatcher](../neon/voice/cli.py#L258) · [Shortcut bindings](../neon/voice/cli.py#L506) · [Wake model](../neon/voice/wake.py#L22) · [TTS provider dispatch](../neon/voice/tts/cli.py#L72)

## Providers and reliability

Gemini, Groq and OpenRouter implement a common request/response interface. Selection depends on configured credentials and model/account eligibility. Session switching changes the active provider. Optional fallback considers configured route order, available quota, cooldown and the remaining request budget. Recovery can return to the primary after eligibility and cooldown checks. Retriable transport and provider failures are bounded by backoff, Retry-After handling, per-attempt limits and the overall deadline. Gemini's default retry allowance is two and Groq/OpenRouter one, subject to route and budget. Voice has a separate bounded budget.

The local quota ledger and profile limits account for observed consumption and available capacity. Token accounting can use provider-reported usage or estimates. It cannot guarantee external provider quota. The agent bounds session context and can compact eligible tool results. Registry declarations are generated from enabled definitions and cached. Optional local classification has off, observe and active modes. Observe measures without changing declarations; active narrows eligible declarations and is an opt-in experimental integration. Policies still apply. Streaming is available for selected tool-free routes and voice usage. Live current model availability, pricing, rate limits, cooldown behavior under real account load and cross-provider parity are UNVERIFIED.

[Router](../neon/llm/router.py#L126) · [Quota](../neon/llm/quota.py) · [Context](../neon/core/conversation_context.py) · [Registry](../neon/tools/registry.py) · [Intent](../neon/intent/selection.py) · [Provider recovery tests](../tests/test_provider_recovery.py) · [Quota tests](../tests/test_quota_manager.py) · [Registry tests](../tests/test_tool_registry_cache.py)

## Permissions, privacy and safety

| Policy | User-facing effect |
|---|---|
| read_only | Eligible queries can return local information. The data may still be sensitive. |
| low_risk | Actions require supported context and a valid target. Runtime policy can require typed confirmation or block the action. |
| confirm | Review the target and type y to approve or n to decline. Some launch cases have a narrow low-risk exception unless configured to always confirm. |
| blocked | The executor denies blocked actions regardless of user phrasing. |

The executor validates the arguments, enablement, current request and target evidence, cancellation and per-turn duplicate attempts. Dynamic authorization binds the action to the validated context. Protected prompts can expire or reject an unresolved target. The registry's nominal level and the final policy decision can differ. Workflow steps inherit their underlying permissions. Recovery after partial execution requires inspecting the desktop state.

Clipboard reads require a direct typed request and local display. Clipboard writes change shared OS state. Screenshots can include sensitive visible content, and saved files consume local storage. Restrict file operations to supported local scopes and review selected results. Terminal diagnostics are narrowly fixed to the Windows version check. Power actions can disrupt sessions and should be tested with mocks or controlled fixtures. Before approving any action, inspect its selected target and save work. Use disposable fixtures for filesystem, editor and calculator examples.

NEON-001 is addressed in the source by canonical credential handling before provider use and by retaining raw and canonical representations for filtering. The router checks structured request and response payloads. Synthetic regression tests are present. This audit did not read real credentials or execute the regression. Configure provider keys only through local settings and redact evidence. Local logs, screenshots, quotas and voice-trust state have access and retention implications. Application filtering is scoped to configured secrets and recognized fields; it is not a general detector of private content. Cloud chat, transcription and synthesis send eligible data to their selected services. Platform restrictions and validation do not amount to a Windows sandbox for the user's account.

[Permission policy](../neon/security/permissions.py#L16) · [Executor](../neon/tools/execution.py#L112) · [Typed prompt](../main.py#L115) · [Settings](../neon/core/config.py#L26) · [Credential check](../neon/llm/router.py#L510) · [Synthetic tests](../tests/test_credential_normalization.py)


## Architecture

### Overall

~~~mermaid
flowchart LR
    Entry[main.py] --> Config[Settings]
    Entry --> Agent[NeonAgent]
    Entry --> Voice[VoiceCommands]
    Voice --> Agent
    Agent --> Router[RoutedProvider]
    Router --> Providers[Gemini / Groq / OpenRouter]
    Agent --> Registry[ToolRegistry]
    Agent --> Executor[ToolExecutor]
    Executor --> Policy[PermissionPolicy]
    Executor --> Domains[Desktop domain handlers]
    Router --> Usage[Quota / provider audit]
    Executor --> Audit[Tool audit]
~~~

### Text turn

~~~mermaid
flowchart LR
    Prompt[Typed input] --> Dispatch{Slash command?}
    Dispatch -->|Yes| CLI[Local command dispatch]
    Dispatch -->|No| Prep[Prepare request and bounded context]
    Prep --> Route[Provider]
    Route --> Resp[Agent response handling]
    Resp -->|Eligible tool call| Exec[Validate and execute]
    Exec --> Resp
    Resp --> Print[Terminal response]
~~~

### Voice turn

~~~mermaid
flowchart LR
    Input[Mic / F8 / optional local wake] --> Capture[Bounded capture or VAD]
    Capture --> Gate{STT consent}
    Gate -->|Allowed| STT[Groq transcription]
    STT --> Normalize[Language normalization]
    Normalize --> Agent[Agent]
    Agent --> Text[Text response]
    Agent --> TTS[Eligible Edge or SAPI speech]
    TTS --> Follow[Follow-up or standby]
~~~

### Provider fallback

~~~mermaid
flowchart LR
    Turn[Request with budget] --> Eligible[Build eligible candidate route]
    Eligible --> Primary[Try selected route]
    Primary -->|Success| Result[Response]
    Primary -->|Retryable| Budget{Capacity and deadline remain?}
    Budget -->|Yes| Retry[Bounded retry or enabled fallback]
    Retry --> Primary
    Budget -->|No| Error[Provider failure]
    Result --> Next[Reassess primary eligibility on later turns]
~~~

### Authorization and execution

~~~mermaid
flowchart LR
    Call[Tool call] --> Schema[Resolve enabled tool and validate schema]
    Schema --> Evidence[Check target / request evidence]
    Evidence --> Policy{Effective permission}
    Policy -->|Protected| Typed{Typed approval}
    Typed -->|Approved| State[Recheck state, cancellation and repeats]
    Policy -->|Allowed| State
    Policy -->|Blocked| Reject[Report denial]
    Typed -->|Declined or expired| Reject
    State --> Handler[Native handler]
    Handler --> Result[Structured result / audit]
~~~

### Multi-step workflows

~~~mermaid
flowchart LR
    Goal[Workflow request] --> Resolve[Validate bounded plan and context]
    Resolve --> Target{Target resolved?}
    Target -->|No| Clarify[Clarify or stop]
    Target -->|Yes| Step[Process eligible step through executor]
    Step -->|More successful steps| Step
    Step -->|Finished or interrupted| Report[Report completed steps and outcome]
~~~

[Agent](../neon/core/agent.py#L89) · [Request models](../neon/core/agent_request.py) · [Response handling](../neon/core/agent_response.py) · [Conversation context](../neon/core/conversation_context.py) · [Desktop intents](../neon/desktop/intents.py)

## Testing coverage and manual evidence

The offline inventory command confirmed that the checked-in schema, policy metadata, dependencies and provider order match current source. The 1,334 automated passes and 15/15 smoke passes are maintainer-reported baseline figures. No manual checks or pytest suite were run for this audit. Existing documentation contains historical acceptance examples and manual instructions. The original approximately 162-prompt checklist with identifiers and case-level results was unavailable in the repository documentation inspected. Preserve any original results when it is supplied. Until then, individual manual results are UNVERIFIED.

The parametrized dispatch contract uses mocked handlers, request authorization and confirmation. It checks all 64 tools for valid dispatch, unexpected arguments and cancellation before dispatch. It also checks evidence denial for guarded tools, voice deferral and typed approval for statically confirmed tools, and duplicate dispatch for mutable registrations. It does not validate the real native handler, the dynamic callback or natural-language route for every tool. [Shared dispatch contract](../tests/test_permission_contract.py#L261)

Domain suites cover application discovery, Windows windows, file discovery/management, input, output, power, screenshots, system readings and capability probes. Cross-cutting suites cover schema, orchestration, permissions, voice, providers, quota, fallback and synthetic credential filtering. Per-record tests in this audit are discoverable implementation references; the listed scenario signals come from test names and require assertion review before assigning detailed scenario coverage. Real backend Windows behavior, recognition accuracy and live provider reliability remain distinct from mock-backed regression cases.

When the checklist is supplied, import each original ID, prompt and report verbatim. Attach domain, exact tool/workflow, fixture, expected tool selection, expected UI outcome, confirmation path and environment. Record outcome, timestamp, source and duplicate group. For each tool track success, invalid and missing arguments, ambiguity, denial, approval, cancellation, execution error, repeat, voice and workflows using pass/fail/pending/blocked/not applicable with evidence. Use isolated fixtures or mocks for power, input, deletion, overwrites and suspend/restart. No real credentials, personal paths, screenshots or recordings belong in shared evidence.

[Inventory snapshot](../tests/tool_inventory.json) · [Offline comparator](../scripts/update_tool_inventory.py) · [Permission tests](../tests/test_permission_contract.py) · [Agent orchestration tests](../tests/test_agent_orchestration.py) · [Voice mode tests](../tests/test_voice_mode.py) · [Windows test fixtures](../tests/support/desktop_windows.py)

## Known limitations and unverified findings

1. UNVERIFIED clean setup and interpreter compatibility on a clean Windows machine.
2. UNVERIFIED individual manual tool and workflow outcomes; original checklist and case-level logs were unavailable.
3. UNVERIFIED current provider model availability, eligibility, pricing and live fallback.
4. UNVERIFIED recognition quality, individual voices and wake false activations across languages and devices.
5. UNVERIFIED OS access edge cases, especially elevated windows, Windows power policy, unsupported monitors and sensors.
6. UNVERIFIED detailed scenario coverage where no exact tool reference was located or only test-name signals were identified.
7. UNVERIFIED wire-level privacy, retention under real account policies and local ACL behavior.
8. UNVERIFIED comprehensive multilingual natural-language prompt outcomes. English, Hindi and Hinglish prompts here are proposed cases pending target and language validation.

Confirmed scope constraints include network dependence for conversation and STT, optional wake and intent assets, no arbitrary terminal shell, no arbitrary workflow actions, constrained desktop automation targets, and no comprehensive manual acceptance.


## Documentation gaps by priority

| ID | Priority | Area | Problem | Evidence | Correction | Destination |
| --- | --- | --- | --- | --- | --- | --- |
| DOC-01 | P0 | README desktop actions | A first-user path should put cancellation and target review next to destructive examples | [neon/security/permissions.py:1](../neon/security/permissions.py#L1) | Consolidate approval, denial and safe fixtures | USER_MANUAL.md |
| DOC-02 | P1 | README setup | Fresh install and first reply require navigating across provider sections | [neon/core/config.py:1](../neon/core/config.py#L1) | Document one start-to-first-reply path | USER_MANUAL.md |
| DOC-03 | P1 | README voice mode | Startup command and consent prerequisites are dispersed | [neon/voice/cli.py:1](../neon/voice/cli.py#L1) | Document microphone, Groq key, environment and typed consent in sequence | USER_MANUAL.md |
| DOC-04 | P1 | .env.example and README | Template and Python defaults differ for fallback order | [neon/core/config.py:1](../neon/core/config.py#L1) | Explain precedence and both effective orders | USER_MANUAL.md |
| DOC-05 | P1 | Provider setup | Account/credential/model/quota eligibility can prevent startup | [neon/llm/router.py:1](../neon/llm/router.py#L1) | Explain status and route-specific recovery | USER_MANUAL.md |
| DOC-06 | P2 | .env.example | Quota DB and screenshot directory missing from template | [neon/core/config.py:1](../neon/core/config.py#L1) | Document local paths, overrides and retention | USER_MANUAL.md |
| DOC-07 | P2 | README tool sections | Complete schema, argument and permission lookup is dispersed | [tests/tool_inventory.json:1](../tests/tool_inventory.json#L1) | Publish a per-tool reference and capability index | COMMAND_REFERENCE.md |
| DOC-08 | P2 | README workflow sections | Bounded action list and partial results need one documented contract | [neon/core/agent.py:1](../neon/core/agent.py#L1) | Document selection, execution, cancellation and reporting | USER_MANUAL.md |
| DOC-09 | P2 | README and help | Some diagnostics and voice subcommands are only visible in source or separate sections | [neon/voice/cli.py:1](../neon/voice/cli.py#L1) | Collect exact dispatch syntax and modes | COMMAND_REFERENCE.md |
| DOC-10 | P2 | Validation docs | Original roughly 162 cases unavailable | [tests/tool_inventory.json:1](../tests/tool_inventory.json#L1) | Create an import mapping and evidence policy | MANUAL_TEST_CASES.md |
| DOC-11 | P2 | README voice sections | Consent, trust, language and failure paths need one lifecycle | [neon/voice/tts/cli.py:1](../neon/voice/tts/cli.py#L1) | Document cloud boundaries and recoverable local behavior | USER_MANUAL.md |
| DOC-12 | P2 | README architecture | Detailed request, authorization and workflow relationships need current diagrams | [neon/core/agent.py:1](../neon/core/agent.py#L1) | Publish six source-backed diagrams | ARCHITECTURE.md |
| DOC-13 | P2 | README provider descriptions | Model availability and free eligibility are account dependent | [neon/llm/router.py:1](../neon/llm/router.py#L1) | Label runtime settings and account evidence explicitly | USER_MANUAL.md |
| DOC-14 | P2 | Release documentation | Current release scope and historical acceptance are interleaved | [tests/test_credential_normalization.py:1](../tests/test_credential_normalization.py#L1) | Record tagged baselines and acceptance limits | CHANGELOG.md |
| DOC-17 | P2 | Root project guidance | No tracked security reporting policy | [neon/security/permissions.py:1](../neon/security/permissions.py#L1) | Document maintainer-approved reporting and handling | SECURITY.md |
| DOC-15 | P3 | README layout | Setup, manual verification and troubleshooting are repeated | [README.md:1](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L1) | Consolidate future guidance in standalone manual | USER_MANUAL.md |
| DOC-16 | P3 | README naming | Users need both goals and exact registered names | [neon/tools/registry.py:1](../neon/tools/registry.py#L1) | Add task index and exact identifiers in reference | COMMAND_REFERENCE.md |

## Source evidence ledger

References link to definitions, registrations, configuration fields and test functions. Repeated references are consolidated here.

- [README.md:1](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L1)
- [main.py:93](../main.py#L93)
- [neon/core/agent.py:1](../neon/core/agent.py#L1)
- [neon/core/agent.py:162](../neon/core/agent.py#L162)
- [neon/core/agent.py:892](../neon/core/agent.py#L892)
- [neon/core/agent.py:951](../neon/core/agent.py#L951)
- [neon/core/agent.py:1021](../neon/core/agent.py#L1021)
- [neon/core/config.py:1](../neon/core/config.py#L1)
- [neon/core/config.py:114](../neon/core/config.py#L114)
- [neon/core/config.py:115](../neon/core/config.py#L115)
- [neon/core/config.py:116](../neon/core/config.py#L116)
- [neon/core/config.py:117](../neon/core/config.py#L117)
- [neon/core/config.py:118](../neon/core/config.py#L118)
- [neon/core/config.py:119](../neon/core/config.py#L119)
- [neon/core/config.py:120](../neon/core/config.py#L120)
- [neon/core/config.py:121](../neon/core/config.py#L121)
- [neon/core/config.py:122](../neon/core/config.py#L122)
- [neon/core/config.py:123](../neon/core/config.py#L123)
- [neon/core/config.py:124](../neon/core/config.py#L124)
- [neon/core/config.py:125](../neon/core/config.py#L125)
- [neon/core/config.py:126](../neon/core/config.py#L126)
- [neon/core/config.py:127](../neon/core/config.py#L127)
- [neon/core/config.py:128](../neon/core/config.py#L128)
- [neon/core/config.py:129](../neon/core/config.py#L129)
- [neon/core/config.py:130](../neon/core/config.py#L130)
- [neon/core/config.py:131](../neon/core/config.py#L131)
- [neon/core/config.py:132](../neon/core/config.py#L132)
- [neon/core/config.py:133](../neon/core/config.py#L133)
- [neon/core/config.py:134](../neon/core/config.py#L134)
- [neon/core/config.py:135](../neon/core/config.py#L135)
- [neon/core/config.py:136](../neon/core/config.py#L136)
- [neon/core/config.py:137](../neon/core/config.py#L137)
- [neon/core/config.py:138](../neon/core/config.py#L138)
- [neon/core/config.py:139](../neon/core/config.py#L139)
- [neon/core/config.py:140](../neon/core/config.py#L140)
- [neon/core/config.py:141](../neon/core/config.py#L141)
- [neon/core/config.py:142](../neon/core/config.py#L142)
- [neon/core/config.py:143](../neon/core/config.py#L143)
- [neon/core/config.py:144](../neon/core/config.py#L144)
- [neon/core/config.py:145](../neon/core/config.py#L145)
- [neon/core/config.py:146](../neon/core/config.py#L146)
- [neon/core/config.py:147](../neon/core/config.py#L147)
- [neon/core/config.py:148](../neon/core/config.py#L148)
- [neon/core/config.py:149](../neon/core/config.py#L149)
- [neon/core/config.py:150](../neon/core/config.py#L150)
- [neon/core/config.py:159](../neon/core/config.py#L159)
- [neon/core/config.py:160](../neon/core/config.py#L160)
- [neon/core/config.py:161](../neon/core/config.py#L161)
- [neon/core/config.py:162](../neon/core/config.py#L162)
- [neon/core/config.py:163](../neon/core/config.py#L163)
- [neon/core/config.py:164](../neon/core/config.py#L164)
- [neon/core/config.py:165](../neon/core/config.py#L165)
- [neon/core/config.py:166](../neon/core/config.py#L166)
- [neon/core/config.py:167](../neon/core/config.py#L167)
- [neon/core/config.py:168](../neon/core/config.py#L168)
- [neon/core/config.py:169](../neon/core/config.py#L169)
- [neon/core/config.py:170](../neon/core/config.py#L170)
- [neon/core/config.py:171](../neon/core/config.py#L171)
- [neon/core/config.py:172](../neon/core/config.py#L172)
- [neon/core/config.py:173](../neon/core/config.py#L173)
- [neon/core/config.py:174](../neon/core/config.py#L174)
- [neon/core/config.py:175](../neon/core/config.py#L175)
- [neon/core/config.py:176](../neon/core/config.py#L176)
- [neon/core/config.py:177](../neon/core/config.py#L177)
- [neon/core/config.py:178](../neon/core/config.py#L178)
- [neon/core/config.py:179](../neon/core/config.py#L179)
- [neon/core/config.py:180](../neon/core/config.py#L180)
- [neon/core/config.py:181](../neon/core/config.py#L181)
- [neon/core/config.py:182](../neon/core/config.py#L182)
- [neon/core/config.py:183](../neon/core/config.py#L183)
- [neon/core/config.py:184](../neon/core/config.py#L184)
- [neon/core/config.py:185](../neon/core/config.py#L185)
- [neon/core/config.py:186](../neon/core/config.py#L186)
- [neon/core/config.py:187](../neon/core/config.py#L187)
- [neon/core/config.py:188](../neon/core/config.py#L188)
- [neon/core/config.py:189](../neon/core/config.py#L189)
- [neon/core/config.py:190](../neon/core/config.py#L190)
- [neon/core/config.py:191](../neon/core/config.py#L191)
- [neon/core/config.py:192](../neon/core/config.py#L192)
- [neon/core/config.py:193](../neon/core/config.py#L193)
- [neon/core/config.py:194](../neon/core/config.py#L194)
- [neon/core/config.py:195](../neon/core/config.py#L195)
- [neon/core/config.py:196](../neon/core/config.py#L196)
- [neon/core/config.py:197](../neon/core/config.py#L197)
- [neon/core/config.py:198](../neon/core/config.py#L198)
- [neon/core/config.py:199](../neon/core/config.py#L199)
- [neon/core/config.py:200](../neon/core/config.py#L200)
- [neon/core/config.py:201](../neon/core/config.py#L201)
- [neon/desktop/applications/catalog.py:177](../neon/desktop/applications/catalog.py#L177)
- [neon/desktop/applications/catalog.py:182](../neon/desktop/applications/catalog.py#L182)
- [neon/desktop/applications/catalog.py:239](../neon/desktop/applications/catalog.py#L239)
- [neon/desktop/applications/catalog.py:290](../neon/desktop/applications/catalog.py#L290)
- [neon/desktop/capabilities.py:27](../neon/desktop/capabilities.py#L27)
- [neon/desktop/filesystem/discovery.py:443](../neon/desktop/filesystem/discovery.py#L443)
- [neon/desktop/filesystem/discovery.py:466](../neon/desktop/filesystem/discovery.py#L466)
- [neon/desktop/filesystem/discovery.py:502](../neon/desktop/filesystem/discovery.py#L502)
- [neon/desktop/filesystem/discovery.py:512](../neon/desktop/filesystem/discovery.py#L512)
- [neon/desktop/filesystem/discovery.py:547](../neon/desktop/filesystem/discovery.py#L547)
- [neon/desktop/filesystem/management.py:246](../neon/desktop/filesystem/management.py#L246)
- [neon/desktop/filesystem/management.py:404](../neon/desktop/filesystem/management.py#L404)
- [neon/desktop/input/controls.py:453](../neon/desktop/input/controls.py#L453)
- [neon/desktop/input/controls.py:479](../neon/desktop/input/controls.py#L479)
- [neon/desktop/output/controls.py:155](../neon/desktop/output/controls.py#L155)
- [neon/desktop/output/controls.py:183](../neon/desktop/output/controls.py#L183)
- [neon/desktop/output/controls.py:236](../neon/desktop/output/controls.py#L236)
- [neon/desktop/power.py:83](../neon/desktop/power.py#L83)
- [neon/desktop/power.py:87](../neon/desktop/power.py#L87)
- [neon/desktop/power.py:181](../neon/desktop/power.py#L181)
- [neon/desktop/power.py:186](../neon/desktop/power.py#L186)
- [neon/desktop/power.py:207](../neon/desktop/power.py#L207)
- [neon/desktop/power.py:211](../neon/desktop/power.py#L211)
- [neon/desktop/power.py:218](../neon/desktop/power.py#L218)
- [neon/desktop/power.py:251](../neon/desktop/power.py#L251)
- [neon/desktop/screenshots.py:125](../neon/desktop/screenshots.py#L125)
- [neon/desktop/screenshots.py:240](../neon/desktop/screenshots.py#L240)
- [neon/desktop/terminal.py:128](../neon/desktop/terminal.py#L128)
- [neon/desktop/terminal.py:139](../neon/desktop/terminal.py#L139)
- [neon/desktop/windows/service.py:219](../neon/desktop/windows/service.py#L219)
- [neon/desktop/windows/service.py:244](../neon/desktop/windows/service.py#L244)
- [neon/desktop/windows/service.py:261](../neon/desktop/windows/service.py#L261)
- [neon/desktop/windows/service.py:267](../neon/desktop/windows/service.py#L267)
- [neon/desktop/windows/service.py:297](../neon/desktop/windows/service.py#L297)
- [neon/llm/router.py:1](../neon/llm/router.py#L1)
- [neon/security/permissions.py:1](../neon/security/permissions.py#L1)
- [neon/tools/builtin.py:60](../neon/tools/builtin.py#L60)
- [neon/tools/builtin.py:67](../neon/tools/builtin.py#L67)
- [neon/tools/builtin.py:86](../neon/tools/builtin.py#L86)
- [neon/tools/builtin.py:99](../neon/tools/builtin.py#L99)
- [neon/tools/monitoring.py:42](../neon/tools/monitoring.py#L42)
- [neon/tools/monitoring.py:70](../neon/tools/monitoring.py#L70)
- [neon/tools/monitoring.py:83](../neon/tools/monitoring.py#L83)
- [neon/tools/monitoring.py:137](../neon/tools/monitoring.py#L137)
- [neon/tools/monitoring.py:178](../neon/tools/monitoring.py#L178)
- [neon/tools/registry.py:1](../neon/tools/registry.py#L1)
- [neon/voice/cli.py:1](../neon/voice/cli.py#L1)
- [neon/voice/cli.py:258](../neon/voice/cli.py#L258)
- [neon/voice/tts/cli.py:1](../neon/voice/tts/cli.py#L1)
- [neon/voice/tts/cli.py:72](../neon/voice/tts/cli.py#L72)
- [tests/test_application_tools.py:50](../tests/test_application_tools.py#L50)
- [tests/test_application_tools.py:72](../tests/test_application_tools.py#L72)
- [tests/test_application_tools.py:95](../tests/test_application_tools.py#L95)
- [tests/test_application_tools.py:104](../tests/test_application_tools.py#L104)
- [tests/test_application_tools.py:128](../tests/test_application_tools.py#L128)
- [tests/test_application_tools.py:149](../tests/test_application_tools.py#L149)
- [tests/test_application_tools.py:195](../tests/test_application_tools.py#L195)
- [tests/test_application_tools.py:210](../tests/test_application_tools.py#L210)
- [tests/test_application_tools.py:460](../tests/test_application_tools.py#L460)
- [tests/test_application_tools.py:479](../tests/test_application_tools.py#L479)
- [tests/test_application_tools.py:493](../tests/test_application_tools.py#L493)
- [tests/test_chat_providers.py:153](../tests/test_chat_providers.py#L153)
- [tests/test_conversation_context.py:87](../tests/test_conversation_context.py#L87)
- [tests/test_conversation_context.py:110](../tests/test_conversation_context.py#L110)
- [tests/test_conversation_context.py:140](../tests/test_conversation_context.py#L140)
- [tests/test_conversation_context.py:155](../tests/test_conversation_context.py#L155)
- [tests/test_credential_normalization.py:1](../tests/test_credential_normalization.py#L1)
- [tests/test_file_discovery.py:23](../tests/test_file_discovery.py#L23)
- [tests/test_file_discovery.py:41](../tests/test_file_discovery.py#L41)
- [tests/test_file_discovery.py:61](../tests/test_file_discovery.py#L61)
- [tests/test_file_discovery.py:83](../tests/test_file_discovery.py#L83)
- [tests/test_file_discovery.py:110](../tests/test_file_discovery.py#L110)
- [tests/test_file_discovery.py:123](../tests/test_file_discovery.py#L123)
- [tests/test_file_discovery.py:140](../tests/test_file_discovery.py#L140)
- [tests/test_file_discovery.py:154](../tests/test_file_discovery.py#L154)
- [tests/test_file_discovery.py:163](../tests/test_file_discovery.py#L163)
- [tests/test_file_discovery.py:215](../tests/test_file_discovery.py#L215)
- [tests/test_file_discovery.py:269](../tests/test_file_discovery.py#L269)
- [tests/test_file_discovery.py:290](../tests/test_file_discovery.py#L290)
- [tests/test_file_discovery.py:299](../tests/test_file_discovery.py#L299)
- [tests/test_file_discovery.py:308](../tests/test_file_discovery.py#L308)
- [tests/test_file_discovery.py:361](../tests/test_file_discovery.py#L361)
- [tests/test_file_discovery.py:373](../tests/test_file_discovery.py#L373)
- [tests/test_file_discovery.py:385](../tests/test_file_discovery.py#L385)
- [tests/test_file_discovery.py:397](../tests/test_file_discovery.py#L397)
- [tests/test_file_discovery.py:423](../tests/test_file_discovery.py#L423)
- [tests/test_file_discovery.py:433](../tests/test_file_discovery.py#L433)
- [tests/test_file_discovery.py:470](../tests/test_file_discovery.py#L470)
- [tests/test_file_management.py:58](../tests/test_file_management.py#L58)
- [tests/test_file_management.py:83](../tests/test_file_management.py#L83)
- [tests/test_file_management.py:92](../tests/test_file_management.py#L92)
- [tests/test_file_management.py:107](../tests/test_file_management.py#L107)
- [tests/test_file_management.py:127](../tests/test_file_management.py#L127)
- [tests/test_file_management.py:146](../tests/test_file_management.py#L146)
- [tests/test_file_management.py:163](../tests/test_file_management.py#L163)
- [tests/test_file_management.py:181](../tests/test_file_management.py#L181)
- [tests/test_file_management.py:201](../tests/test_file_management.py#L201)
- [tests/test_file_management.py:214](../tests/test_file_management.py#L214)
- [tests/test_file_management.py:229](../tests/test_file_management.py#L229)
- [tests/test_file_management.py:255](../tests/test_file_management.py#L255)
- [tests/test_file_management.py:268](../tests/test_file_management.py#L268)
- [tests/test_file_management.py:350](../tests/test_file_management.py#L350)
- [tests/test_file_management.py:469](../tests/test_file_management.py#L469)
- [tests/test_gemini.py:188](../tests/test_gemini.py#L188)
- [tests/test_input_controls.py:11](../tests/test_input_controls.py#L11)
- [tests/test_input_controls.py:24](../tests/test_input_controls.py#L24)
- [tests/test_input_controls.py:32](../tests/test_input_controls.py#L32)
- [tests/test_input_controls.py:47](../tests/test_input_controls.py#L47)
- [tests/test_input_controls.py:63](../tests/test_input_controls.py#L63)
- [tests/test_input_controls.py:75](../tests/test_input_controls.py#L75)
- [tests/test_input_controls.py:88](../tests/test_input_controls.py#L88)
- [tests/test_input_controls.py:106](../tests/test_input_controls.py#L106)
- [tests/test_input_controls.py:124](../tests/test_input_controls.py#L124)
- [tests/test_input_controls.py:133](../tests/test_input_controls.py#L133)
- [tests/test_input_controls.py:150](../tests/test_input_controls.py#L150)
- [tests/test_input_controls.py:161](../tests/test_input_controls.py#L161)
- [tests/test_input_controls.py:169](../tests/test_input_controls.py#L169)
- [tests/test_input_controls.py:184](../tests/test_input_controls.py#L184)
- [tests/test_input_controls.py:193](../tests/test_input_controls.py#L193)
- [tests/test_input_controls.py:242](../tests/test_input_controls.py#L242)
- [tests/test_input_controls.py:261](../tests/test_input_controls.py#L261)
- [tests/test_input_controls.py:271](../tests/test_input_controls.py#L271)
- [tests/test_input_controls.py:411](../tests/test_input_controls.py#L411)
- [tests/test_input_controls.py:432](../tests/test_input_controls.py#L432)
- [tests/test_input_controls.py:473](../tests/test_input_controls.py#L473)
- [tests/test_intent_router.py:61](../tests/test_intent_router.py#L61)
- [tests/test_intent_router.py:87](../tests/test_intent_router.py#L87)
- [tests/test_intent_router.py:142](../tests/test_intent_router.py#L142)
- [tests/test_intent_router.py:217](../tests/test_intent_router.py#L217)
- [tests/test_localized_voice_readings.py:55](../tests/test_localized_voice_readings.py#L55)
- [tests/test_localized_voice_readings.py:76](../tests/test_localized_voice_readings.py#L76)
- [tests/test_localized_voice_readings.py:86](../tests/test_localized_voice_readings.py#L86)
- [tests/test_localized_voice_readings.py:141](../tests/test_localized_voice_readings.py#L141)
- [tests/test_monitoring.py:25](../tests/test_monitoring.py#L25)
- [tests/test_monitoring.py:44](../tests/test_monitoring.py#L44)
- [tests/test_monitoring.py:60](../tests/test_monitoring.py#L60)
- [tests/test_monitoring.py:78](../tests/test_monitoring.py#L78)
- [tests/test_monitoring.py:96](../tests/test_monitoring.py#L96)
- [tests/test_monitoring.py:113](../tests/test_monitoring.py#L113)
- [tests/test_monitoring.py:125](../tests/test_monitoring.py#L125)
- [tests/test_monitoring.py:162](../tests/test_monitoring.py#L162)
- [tests/test_multi_provider.py:225](../tests/test_multi_provider.py#L225)
- [tests/test_output_controls.py:66](../tests/test_output_controls.py#L66)
- [tests/test_output_controls.py:82](../tests/test_output_controls.py#L82)
- [tests/test_output_controls.py:90](../tests/test_output_controls.py#L90)
- [tests/test_output_controls.py:105](../tests/test_output_controls.py#L105)
- [tests/test_output_controls.py:127](../tests/test_output_controls.py#L127)
- [tests/test_output_controls.py:148](../tests/test_output_controls.py#L148)
- [tests/test_output_controls.py:164](../tests/test_output_controls.py#L164)
- [tests/test_output_controls.py:190](../tests/test_output_controls.py#L190)
- [tests/test_output_controls.py:199](../tests/test_output_controls.py#L199)
- [tests/test_output_controls.py:209](../tests/test_output_controls.py#L209)
- [tests/test_output_controls.py:227](../tests/test_output_controls.py#L227)
- [tests/test_output_controls.py:271](../tests/test_output_controls.py#L271)
- [tests/test_output_controls.py:292](../tests/test_output_controls.py#L292)
- [tests/test_output_controls.py:308](../tests/test_output_controls.py#L308)
- [tests/test_output_controls.py:452](../tests/test_output_controls.py#L452)
- [tests/test_output_controls.py:525](../tests/test_output_controls.py#L525)
- [tests/test_output_controls.py:547](../tests/test_output_controls.py#L547)
- [tests/test_permission_contract.py:99](../tests/test_permission_contract.py#L99)
- [tests/test_phase1_hardening.py:220](../tests/test_phase1_hardening.py#L220)
- [tests/test_power_terminal.py:50](../tests/test_power_terminal.py#L50)
- [tests/test_power_terminal.py:78](../tests/test_power_terminal.py#L78)
- [tests/test_power_terminal.py:87](../tests/test_power_terminal.py#L87)
- [tests/test_power_terminal.py:97](../tests/test_power_terminal.py#L97)
- [tests/test_power_terminal.py:120](../tests/test_power_terminal.py#L120)
- [tests/test_power_terminal.py:167](../tests/test_power_terminal.py#L167)
- [tests/test_power_terminal.py:188](../tests/test_power_terminal.py#L188)
- [tests/test_reading_freshness.py:74](../tests/test_reading_freshness.py#L74)
- [tests/test_system_tools.py:79](../tests/test_system_tools.py#L79)
- [tests/test_tool_registry_cache.py:103](../tests/test_tool_registry_cache.py#L103)
- [tests/test_tool_registry_cache.py:124](../tests/test_tool_registry_cache.py#L124)
- [tests/test_window_tools.py:32](../tests/test_window_tools.py#L32)
- [tests/test_window_tools.py:109](../tests/test_window_tools.py#L109)
- [tests/test_window_tools.py:130](../tests/test_window_tools.py#L130)
- [tests/test_window_tools.py:161](../tests/test_window_tools.py#L161)
- [tests/test_window_tools.py:171](../tests/test_window_tools.py#L171)
- [tests/test_window_tools.py:242](../tests/test_window_tools.py#L242)
- [tests/test_window_tools.py:335](../tests/test_window_tools.py#L335)
- [tests/test_window_tools.py:375](../tests/test_window_tools.py#L375)
- [tests/test_window_tools.py:402](../tests/test_window_tools.py#L402)
- [tests/test_window_tools.py:502](../tests/test_window_tools.py#L502)
- [tests/test_window_tools.py:572](../tests/test_window_tools.py#L572)
- [tests/tool_inventory.json:1](../tests/tool_inventory.json#L1)
- [tests/tool_inventory.json:102](../tests/tool_inventory.json#L102)
- [tests/tool_inventory.json:126](../tests/tool_inventory.json#L126)
- [tests/tool_inventory.json:150](../tests/tool_inventory.json#L150)
- [tests/tool_inventory.json:174](../tests/tool_inventory.json#L174)
- [tests/tool_inventory.json:198](../tests/tool_inventory.json#L198)
- [tests/tool_inventory.json:237](../tests/tool_inventory.json#L237)
- [tests/tool_inventory.json:261](../tests/tool_inventory.json#L261)
- [tests/tool_inventory.json:302](../tests/tool_inventory.json#L302)
- [tests/tool_inventory.json:326](../tests/tool_inventory.json#L326)
- [tests/tool_inventory.json:361](../tests/tool_inventory.json#L361)
- [tests/tool_inventory.json:385](../tests/tool_inventory.json#L385)
- [tests/tool_inventory.json:424](../tests/tool_inventory.json#L424)
- [tests/tool_inventory.json:448](../tests/tool_inventory.json#L448)
- [tests/tool_inventory.json:472](../tests/tool_inventory.json#L472)
- [tests/tool_inventory.json:507](../tests/tool_inventory.json#L507)
- [tests/tool_inventory.json:538](../tests/tool_inventory.json#L538)
- [tests/tool_inventory.json:575](../tests/tool_inventory.json#L575)
- [tests/tool_inventory.json:652](../tests/tool_inventory.json#L652)
- [tests/tool_inventory.json:691](../tests/tool_inventory.json#L691)
- [tests/tool_inventory.json:737](../tests/tool_inventory.json#L737)
- [tests/tool_inventory.json:803](../tests/tool_inventory.json#L803)
- [tests/tool_inventory.json:827](../tests/tool_inventory.json#L827)
- [tests/tool_inventory.json:860](../tests/tool_inventory.json#L860)
- [tests/tool_inventory.json:893](../tests/tool_inventory.json#L893)
- [tests/tool_inventory.json:926](../tests/tool_inventory.json#L926)
- [tests/tool_inventory.json:959](../tests/tool_inventory.json#L959)
- [tests/tool_inventory.json:992](../tests/tool_inventory.json#L992)
- [tests/tool_inventory.json:1016](../tests/tool_inventory.json#L1016)
- [tests/tool_inventory.json:1040](../tests/tool_inventory.json#L1040)
- [tests/tool_inventory.json:1074](../tests/tool_inventory.json#L1074)
- [tests/tool_inventory.json:1117](../tests/tool_inventory.json#L1117)
- [tests/tool_inventory.json:1141](../tests/tool_inventory.json#L1141)
- [tests/tool_inventory.json:1165](../tests/tool_inventory.json#L1165)
- [tests/tool_inventory.json:1189](../tests/tool_inventory.json#L1189)
- [tests/tool_inventory.json:1227](../tests/tool_inventory.json#L1227)
- [tests/tool_inventory.json:1274](../tests/tool_inventory.json#L1274)
- [tests/tool_inventory.json:1330](../tests/tool_inventory.json#L1330)
- [tests/tool_inventory.json:1513](../tests/tool_inventory.json#L1513)
- [tests/tool_inventory.json:1639](../tests/tool_inventory.json#L1639)
- [tests/tool_inventory.json:1725](../tests/tool_inventory.json#L1725)
- [tests/tool_inventory.json:1767](../tests/tool_inventory.json#L1767)
- [tests/tool_inventory.json:1950](../tests/tool_inventory.json#L1950)
- [tests/tool_inventory.json:1992](../tests/tool_inventory.json#L1992)
- [tests/tool_inventory.json:2048](../tests/tool_inventory.json#L2048)
- [tests/tool_inventory.json:2110](../tests/tool_inventory.json#L2110)
- [tests/tool_inventory.json:2172](../tests/tool_inventory.json#L2172)
- [tests/tool_inventory.json:2274](../tests/tool_inventory.json#L2274)
- [tests/tool_inventory.json:2370](../tests/tool_inventory.json#L2370)
- [tests/tool_inventory.json:2448](../tests/tool_inventory.json#L2448)
- [tests/tool_inventory.json:2516](../tests/tool_inventory.json#L2516)
- [tests/tool_inventory.json:2540](../tests/tool_inventory.json#L2540)
- [tests/tool_inventory.json:2564](../tests/tool_inventory.json#L2564)
- [tests/tool_inventory.json:2622](../tests/tool_inventory.json#L2622)
- [tests/tool_inventory.json:2702](../tests/tool_inventory.json#L2702)
- [tests/tool_inventory.json:2764](../tests/tool_inventory.json#L2764)
- [tests/tool_inventory.json:2836](../tests/tool_inventory.json#L2836)
- [tests/tool_inventory.json:2917](../tests/tool_inventory.json#L2917)
- [tests/tool_inventory.json:2969](../tests/tool_inventory.json#L2969)
- [tests/tool_inventory.json:3054](../tests/tool_inventory.json#L3054)
- [tests/tool_inventory.json:3108](../tests/tool_inventory.json#L3108)
- [tests/tool_inventory.json:3132](../tests/tool_inventory.json#L3132)
- [tests/tool_inventory.json:3166](../tests/tool_inventory.json#L3166)
- [tests/tool_inventory.json:3190](../tests/tool_inventory.json#L3190)
- [tests/tool_inventory.json:3307](../tests/tool_inventory.json#L3307)
- [tests/tool_inventory.json:3334](../tests/tool_inventory.json#L3334)
- [tests/tool_inventory.json:3384](../tests/tool_inventory.json#L3384)
- [tests/tool_inventory.json:3501](../tests/tool_inventory.json#L3501)
- [tests/tool_inventory.json:3601](../tests/tool_inventory.json#L3601)
