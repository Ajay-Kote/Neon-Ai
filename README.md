# NEON

NEON is a modular, cloud-first personal AI assistant for Windows. Its terminal
chat defaults to Gemini and keeps the last 12 completed exchanges in memory for the
current session. NEON is prompted to respond in English, Hindi, or Hinglish,
matching the user's language.

## Architecture

- `neon/core/` loads configuration, defines NEON's system prompt, and manages
  the conversation.
- `neon/llm/` defines shared request and response models, routes requests, and
  adapts Gemini, GroqCloud, and OpenRouter to the shared interface.
- `neon/voice/` discovers microphones, captures bounded PCM in memory, and
  provides local terminal diagnostics.
- `neon/tools/`, `neon/security/`, `neon/memory/`, and `neon/utils/` will
  hold tool integrations, permission checks, memory, and shared utilities.
- `data/` and `logs/` hold local runtime files. Git ignores their contents.
- `tests/` holds automated checks.

## Windows setup

To create a fresh environment from the project root in PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

If `.env` is missing, copy it from `.env.example`. Set `GEMINI_API_KEY` and
`GEMINI_MODEL` in your local `.env`. `LLM_PROVIDER` and `LOG_LEVEL` default to
`gemini` and `INFO`. Process environment variables take precedence.

```powershell
.\.venv\Scripts\python.exe main.py
.\.venv\Scripts\python.exe -m pytest
```

If Windows denies access to pytest's temporary directory, use a unique base
directory in the workspace and disable pytest's cache for that run:

```powershell
.\.venv\Scripts\python.exe -m pytest -q --basetemp=".pytest-temp-$([guid]::NewGuid())" -p no:cacheprovider
```

Git ignores the generated `.pytest-temp-*` directories.

NEON checks the configured model at startup. If it is unavailable, the
terminal stays open so you can check `/providers` and switch manually.

## Optional providers

Keep your working Gemini settings. To use Groq, add `GROQ_API_KEY`,
`GROQ_MODEL=qwen/qwen3.8-27b`, and set `GROQ_FREE_TIER_CONFIRMED=true` after
checking that the key belongs to a Groq Free-plan organization. Groq's model
catalog does not verify the organization's billing plan. Qwen 3.8 supports
parallel tool requests according to [Groq's tool capability table](https://console.groq.com/docs/tool-use/overview).

To use OpenRouter, add `OPENROUTER_API_KEY` and
`OPENROUTER_MODEL=nvidia/nemotron-3.5-lightning:free`. Use an OpenRouter Free-plan
workspace without bring-your-own-provider credentials. NEON checks that the
key belongs to the Free tier, verifies and pins the explicit model's
tool-capable free endpoint, and sends zero price ceilings.
`LLM_ALLOW_PAID_MODELS=false` is enforced.
The existing direct Gemini connection continues to use the billing settings
of your own Gemini project. [Nemotron free endpoint details](https://openrouter.ai/api/v1/models/nvidia/nemotron-3.5-lightning:free/endpoints)

Use `/providers` for readiness, `/model` for the active model, and
`/switch gemini`, `/switch groq`, or `/switch openrouter` to switch. Use
`/status` for fallback settings and `/tools` to list local tools. Use `/help`,
`/clear`, or `/exit` for help, clearing local history, or quitting.

Automatic fallback starts off. `/auto on` enables it for the current session
and `/auto off` disables it. To opt in at startup, set
`LLM_FALLBACK_ENABLED=true`. `LLM_FALLBACK_ORDER` defaults to
`gemini,groq,openrouter`. NEON starts with the active provider and checks the
configured fallback order for eligible alternatives. Gemini is the default
primary and is available as a manual switch. An automatic switch moves the
active provider to the one that answered successfully. Transient failures
normally trigger a 30-second cooldown, with a provider retry hint taking
precedence. Daily quotas without a usable retry hint receive a conservative
session cooldown. Provider order is independent of measured latency.

OpenRouter model fallback is separate and also starts off. Opt in with
`OPENROUTER_MODEL_FALLBACK_ENABLED=true` and list up to two explicit IDs in
`OPENROUTER_MODEL_FALLBACK_ORDER`, separated by commas. The configured NVIDIA
model is preferred when eligible. Each alternative is checked for zero
pricing, text, and tool calling before use. NEON tries a sibling model only
for a shared upstream rate limit, explicit overload, or unavailable model.
An account-wide or unspecified OpenRouter limit backs off from the whole
account. A safety refusal ends the turn, as does failure during a pinned
tool sequence. Cooldowns are held in session memory.

Baidu's `baidu/ernie-5.5-flash-preview:free` currently advertises tools but
does not support forced `tool_choice=none`, which NEON requires to end a
bounded tool sequence safely. NEON skips that endpoint. Availability and
capabilities of `inclusionai/ling-3.2-flash:free` still need account-level
verification. [Baidu endpoint metadata](https://openrouter.ai/api/v1/models/baidu/ernie-5.5-flash-preview:free/endpoints)

Manual switching and automatic fallback can send recent conversation text to
another cloud provider. Use `/clear` before switching if you want to remove
that context. Tool continuations stay on their original provider. If a turn
stops after tool execution, NEON reports the observed outcomes and keeps the
results in session memory without replaying the actions. Provider requests are
logged to `logs/provider-requests.jsonl` with model, duration, outcome,
normalized error category, retry count, guidance, and token usage when
available. The turn ID links all attempts for a turn. The request ID links
the logical provider request, including its bounded retries, to the tool
calls it produced. Each `logs/tool-executions.jsonl` event includes the
execution ID, provider, and model. The execution ID is shared by the start
and outcome events for that call. Older entries remain valid with those
fields missing. The files omit prompts, arguments, results, and credentials.
Tool execution is denied before the handler if permission fails or the
start event cannot be written. Provider telemetry is best effort.

### Response style and system readings

Set `NEON_RESPONSE_STYLE=concise` (default) or `detailed`. Conversation
continues to follow English, Hindi, and Hinglish inputs. Sensor readouts are
formatted locally from successful results, with two decimal places. Concise
RAM output uses GiB (1,073,741,824 bytes). Detailed output also shows GB
(1,000,000,000 bytes) and exact bytes. Battery charging and AC status are
separate. Unknown readings are marked unavailable. For a sensor turn the
terminal displays the local readout in place of model-generated prose. The
agent's `LLMResponse.user_text` is the presentation field for user-facing
clients.

For recognized current reading requests, NEON omits old readouts from the
provider's context and checks that this turn sampled the requested tools.
If a provider skips a requested tool, NEON samples it locally through the
same permission and audit pipeline. If a provider is unavailable before any
tools run, NEON can still report local readings. A failed tool is reported as
unavailable, and a refusal or failed tool continuation still stops the turn.
Duplicate requests for a sensor reuse its result only within the current
turn. Ask for “previous readings” to see labeled, timestamped session
history. `/clear` removes that history along with ordinary conversation.

### Troubleshooting

- **Shared upstream rate limit** means the hosting endpoint's shared pool
  was limited. Wait for the retry guidance, or use an eligible free model.
- **Account rate limit or daily quota** means changing OpenRouter models
  will not help. Wait for the account limit to reset.
- **Unspecified rate or quota limit** means the API did not provide a
  specific cause. Check the provider dashboard and retry later.
- **Authentication or billing restriction** means check the selected
  provider's key, account, or Free-tier eligibility.
- **Model unavailable** means check the exact ID against the provider's
  current catalog and its tool support.
- **Timeout or network failure** means retry after the cooldown and check
  connectivity. Gemini uses the SDK's 20-second request timeout. Groq and
  OpenRouter use a 5-second connect timeout and 20-second read/write limits.
  These are per attempt and per operation. One retry with a short backoff can
  put two read timeouts at about 40.5 seconds plus connection overhead.
- **Invalid request, malformed response, or safety refusal** stops the
  affected turn. Rephrase or correct the request where appropriate.

### Manual model discovery

Run from the project root. This Groq command reads the key locally and prints
only model IDs. Compare the IDs with the provider's model and tool docs.

```powershell
@'
import os
import httpx
from dotenv import dotenv_values

key = os.environ.get("GROQ_API_KEY") or dotenv_values(".env", interpolate=False).get("GROQ_API_KEY")
if not key:
    raise SystemExit("Set GROQ_API_KEY first.")
try:
    response = httpx.get("https://api.groq.com/openai/v1/models",
                         headers={"Authorization": f"Bearer {key}"}, timeout=10)
except httpx.HTTPError:
    raise SystemExit("Could not reach the Groq catalog.") from None
if not response.is_success:
    raise SystemExit(f"Groq catalog request failed (HTTP {response.status_code}).")
for item in response.json()["data"]:
    print(item["id"])
'@ | .\.venv\Scripts\python.exe -

$catalog = Invoke-RestMethod 'https://openrouter.ai/api/v1/models?supported_parameters=tools'
$catalog.data | Where-Object {
    $_.id -like '*:free' -and $_.supported_parameters -contains 'tool_choice' -and
    $_.pricing.prompt -eq '0' -and $_.pricing.completion -eq '0'
} | Select-Object -ExpandProperty id
```

With fallback off, manually switch to each configured provider and ask
“Meri battery, RAM aur CPU usage check karo.” The `/model` command shows which
provider answered. The tool audit should show the corresponding completed
readings. Availability, latency, language quality, and whether the model
requests multiple tools together can vary by endpoint.

Ask NEON for the local time, or try “Tell me my battery, RAM and CPU
percentages” to use its read-only system tools together. CPU usage is sampled
on demand over 100 ms. Battery readings can be unavailable on systems that
do not report them. The active provider can request registered tools. NEON
validates their arguments and checks permissions before executing them. New
tools require explicit registration in trusted Python code and default to
requiring confirmation. The CLI writes
tool names, timestamps, and outcomes to `logs/tool-executions.jsonl`. Tool
arguments and results stay out of that log. Tool results are sent back to
the same provider to generate the final answer.

## Voice foundation

NEON can list Windows microphone inputs and run a short local recording diagnostic. Install the dependencies from the project root using the existing virtual environment.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe main.py
```

The voice backend uses `sounddevice` and PortAudio. It captures mono signed 16-bit PCM using a raw input stream.

| Setting | Default | Accepted values |
| --- | --- | --- |
| `NEON_VOICE_ENABLED` | `false` | `true` or `false`. Sets initial session activation only. |
| `NEON_MIC_DEVICE` | `default` | `default` or a non-negative index from `/voice devices`. |
| `NEON_AUDIO_SAMPLE_RATE` | `16000` | Integer Hz from 8000 to 48000. The selected device must support the requested mono format. |
| `NEON_AUDIO_RECORD_SECONDS` | `5` | Seconds from 0.1 through the configured maximum. |
| `NEON_AUDIO_MAX_RECORD_SECONDS` | `30` | Seconds from 0.1 through 60. |

Enter these commands at the NEON prompt to verify the microphone.

```text
/voice status
/voice devices
/voice on
/voice test
/voice off
```

`/voice devices` lists input-capable endpoints, their indices, input channels and reported default sample rates. It is available while voice is disabled and does not open a recording stream. To use a specific microphone, set `NEON_MIC_DEVICE` in your local `.env` and restart NEON. Recheck the index after changing audio hardware. The same physical microphone can appear under several Windows audio interfaces.

After the recording notice, speak or make a sound near the microphone. Check the duration, sample count, PCM byte size, peak and RMS levels at completion. Repeat quietly to check the low-signal flag. The flag uses an RMS threshold of 64 PCM counts. The clipping flag indicates that at least one sample reached a 16-bit PCM limit. Both flags measure amplitude only. Press Ctrl+C during the diagnostic to cancel it and return to the prompt. The diagnostic occupies the prompt while recording, so use Ctrl+C for immediate cancellation and `/voice off` to disable subsequent recordings.

If the format check fails, try the device's reported default sample rate within NEON's supported range, or choose another device. NEON uses the requested sample rate for capture and requires the selected device to accept it. If the device is missing, reconnect it and check **Settings → System → Sound → Input**. Restart NEON if the audio backend still shows the old device list.

For permission errors on Windows 11, open **Settings → Privacy & security → Microphone** and enable microphone access and desktop app access. On Windows 10, open **Settings → Privacy → Microphone**. [Microsoft microphone permission instructions](https://support.microsoft.com/en-us/windows/privacy/turn-on-app-permissions-for-your-microphone-in-windows).

The microphone opens only for an explicit capture command while voice is enabled. `/voice test` is local-only, including when cloud transcription is authorized. NEON holds PCM in memory and releases its buffers afterward. The microphone is available through the voice commands and stays outside the LLM tool registry.

## Speech-to-text

The voice package validates the recording locally, then passes it to a provider-independent speech-to-text interface. The Groq adapter sends one in-memory WAV over HTTPS and returns the transcript, model, language preference, audio duration, and measured request latency. The transcript is displayed in the terminal. Chat and tool execution still use typed messages and the existing conversational provider. Text-to-speech, wake words, and background listening are outside this implementation.

### Groq setup and privacy

1. In Groq Console, select the organization and project associated with your API key. Verify that the organization is on the **Free** plan under **Settings → Billing** and that the model is available within its **Limits** and model permissions. Both supported Whisper models appear in Groq's Free-plan table. Check the Console for your organization's actual quotas. [Groq billing FAQ](https://console.groq.com/docs/billing-faqs) · [Rate limits](https://console.groq.com/docs/rate-limits) · [Model permissions](https://console.groq.com/docs/model-permissions)
2. Use the existing `GROQ_API_KEY` in your local `.env`. Set `NEON_STT_CLOUD_ENABLED=true` and restart NEON. Keep your existing `LLM_PROVIDER` and chat model. Groq chat's `GROQ_FREE_TIER_CONFIRMED` setting is separate from the per-session STT confirmation.
3. In NEON, run `/voice on` and `/voice stt on`. Answer yes to both the Free-plan confirmation and the audio-upload prompt. The authorization is revoked by `/voice stt off`, `/voice off`, or exiting NEON.

NEON relies on your Free-plan confirmation because an API key does not establish billing status. NEON cannot guarantee zero cost when organization billing is managed externally. It never upgrades the account, enables billing, retries an upload, or falls back to another model or provider for STT.

Only `/voice transcribe` sends audio to Groq. NEON creates no audio files and logs no audio, credentials, provider response bodies, or transcripts. Groq's retention policy and the organization's data controls govern audio and transcripts after upload. Use a direct HTTPS connection that can reach `api.groq.com`. The STT client does not use environment-configured HTTP proxies. [Groq data controls and retention](https://console.groq.com/docs/your-data)

### Settings and commands

| Setting | Default | Supported values |
| --- | --- | --- |
| `NEON_STT_CLOUD_ENABLED` | `false` | `true` permits requesting session authorization. |
| `NEON_STT_PROVIDER` | `groq` | `groq` |
| `NEON_STT_MODEL` | `whisper-large-v3-turbo` | `whisper-large-v3-turbo`, `whisper-large-v3` |
| `NEON_STT_LANGUAGE` | `auto` | `auto` preserves provider output, `en` selects English, `hi` selects Hindi (Devanagari), and `hinglish` selects Roman-script Hindi-English. |
| `NEON_STT_TIMEOUT_SECONDS` | `20` | 1–60 seconds for network I/O, with connection setup capped at 5 seconds. |

| Command | Behavior |
| --- | --- |
| `/voice stt status` | Shows STT settings, key presence, and session authorization. |
| `/voice stt on` | Requests Free-plan confirmation and permission to upload audio for the session. |
| `/voice stt off` | Revokes upload permission and leaves local microphone diagnostics available. |
| `/voice stt language <auto\|en\|hi\|hinglish>` | Sets the language for this session. |
| `/voice transcribe [--seconds SECONDS]` | Records one clip and displays the transcript and diagnostics after local checks and an authorized upload. The optional duration applies to one clip and must be between 0.1 seconds and `NEON_AUDIO_MAX_RECORD_SECONDS`. |

In `auto` and `hinglish`, NEON omits the language field so Groq detects the input language. In `en` and `hi`, NEON sends the selected code. Only `hinglish` adds a style prompt requesting Roman-script output and asking Whisper to preserve technical terms, app and contact names, numbers, commands, and wording. Prompt guidance is best effort. Groq's JSON response does not include reliable detected-language metadata. [Groq speech-to-text guide](https://console.groq.com/docs/speech-to-text) · [Transcription API](https://console.groq.com/docs/api-reference)

### Local Hinglish normalization

The provider-independent normalizer uses the pinned `indic-transliteration==2.3.82` package (MIT) for offline Devanagari transliteration. It loads the library only when a Hinglish transcript contains Devanagari words, applies readable Hindi spelling conventions and a small set of exact loanword spellings, and converts Devanagari digits to their ASCII equivalents. Existing Roman text, whitespace and punctuation are preserved within the transcript. Install the pinned dependency with `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`. [indic-transliteration release](https://pypi.org/project/indic-transliteration/2.3.82/)

| Provider transcript | Hinglish display |
| --- | --- |
| नियोन मेरे लाप्टॉप का बैटरी परसंटेज बताओ | Neon mere laptop ka battery percentage batao |
| Neon Chrome open करो YouTube पर Java Tutorial | Neon Chrome open karo YouTube par Java Tutorial |

The normalizer adds no words or punctuation. It cannot recover clipped or unrecognized speech or infer the exact spelling of arbitrary names. Informal Roman Hindi has multiple valid spellings, and unfamiliar words may be rendered phonetically. If normalization fails, NEON displays the original transcript and a status message. The result keeps `text` and `original_text` for in-memory debugging and exposes `normalized_text`, normalization status, and separate latency. NEON does not log either transcript.

### Manual tests and troubleshooting

Start NEON with `.\.venv\Scripts\python.exe main.py` from PowerShell. Complete the Groq setup above, check `/voice stt status`, then choose a language and run `/voice transcribe` once for each example you want to try. Each successful upload consumes quota.

| Language command | What to say after the recording notice |
| --- | --- |
| `/voice stt language en` | “Hello NEON, how are you?” or “How much RAM is currently being used?” |
| `/voice stt language hi` | “आज का समय क्या है?” or “मेरे लैपटॉप की बैटरी कितनी है?” |
| `/voice stt language hinglish` | “NEON mere laptop ki battery kitni hai?” or “Aaj weather kaisa hai?” |
| `/voice stt language auto` | Use the same Hinglish phrase and compare the provider's original script. |

For a longer sentence, run `/voice transcribe --seconds 8` and start speaking after the recording notice. The duration of subsequent commands returns to the configured default. A longer recording can prevent the end of a sentence from being cut off. It cannot correct recognition errors.

Try recording quietly to verify the local low-signal rejection, then use `/voice test` to check microphone levels without uploading. This is the same amplitude check as local diagnostics. If you get HTTP 401, check the key in your local configuration. For HTTP 403 or an unavailable model, check project model access in Groq Console. For HTTP 429, check organization limits and wait before trying again. For DNS, TLS or timeout errors, check network connectivity and consider a shorter recording.

Ctrl+C cancels local recording. During the synchronous HTTPS request, interruption can wait for a blocking network operation to return or time out. Cancelling locally cannot recall audio Groq has already received.

## Phase 1 status

The provider-independent chat loop, bounded in-memory history, native tool
calling, local permissions, opt-in fallback, deterministic system readings,
and correlated audit logs are implemented. Gemini, Groq, and NVIDIA on
OpenRouter were live verified before this hardening stage. Use
`python -m pytest` through the virtual environment for mocked failure checks
without consuming quota. Failure-triggered fallback and the optional
OpenRouter alternatives still need live observation on compatible accounts
when naturally available. Speech synthesis, wake words,
application control, local inference, and persistent personal memory remain deferred.
