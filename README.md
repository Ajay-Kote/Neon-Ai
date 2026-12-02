# NEON

NEON is a modular, cloud-first personal AI assistant for Windows. Its terminal
chat defaults to Gemini and keeps the last 12 completed exchanges in memory for the
current session. NEON is prompted to respond in English, Hindi, or Hinglish,
matching the user's language.

## Architecture

- `neon/core/agent.py` owns the session and dispatches workflows.
  `agent_request.py` prepares capability declarations and provider rounds,
  `agent_response.py` formats outcomes and redacts local results from history,
  and `conversation_context.py` selects the history sent to the provider.
  Configuration and reusable prompts live in `config.py` and `prompts.py`.
- `neon/llm/` defines shared request and response models, routes requests, and
  adapts Gemini, GroqCloud, and OpenRouter to the shared interface.
- `neon/voice/` discovers microphones, captures bounded PCM in memory, and
  provides local terminal diagnostics.
- `neon/tools/`, `neon/security/`, `neon/memory/`, and `neon/utils/` hold
  tool integrations, permission checks, memory, and shared utilities.
- `neon/desktop/` contains the Windows desktop integrations. The
  `applications/`, `windows/`, `filesystem/`, `input/`, and `output/`
  packages group each domain's services, native adapters, and feedback.
  Shared platform, COM, capability discovery, and plan infrastructure live
  at the desktop root alongside screenshot, power, and restricted terminal
  utilities.
- `data/` and `logs/` hold local runtime files. Git ignores their contents.
- `tests/` holds automated checks.

### Offline validation and inventory

From the repository root, use the project virtual environment.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m scripts.update_tool_inventory
git diff --check
```

The [inventory snapshot](tests/tool_inventory.json) records **64 registered
tools and four workflows**, with schema and declaration order, capabilities,
authorization metadata, and workflow dependencies. The four workflow
declarations are in `neon/core/agent_request.py`. Availability and context
determine which declarations a given request receives. For an intentional
inventory change, run the inventory command with `--write`, review the JSON
diff, and rerun the check and provider serializer tests in
`tests/test_intent_router.py`.

### Local runtime files and retention

| Location | Contents |
| --- | --- |
| `.env` | Local credentials and user settings. Use `.env.example` as the shareable template. |
| `data/provider-quota.sqlite3` | Local quota ledger and SQLite sidecars. |
| `data/voice-trust.json`, `data/intent-model/` | Local voice grants and downloaded intent assets and caches. |
| `logs/provider-requests.jsonl`, `logs/provider-requests-diagnostics.jsonl` | Provider, model, request correlation, latency, token counts, and routing metadata. |
| `logs/tool-executions.jsonl` | Tool names, outcomes, execution IDs, and request correlation. |
| `benchmarks/results/` | Optional generated benchmark reports. Benchmark scripts live in `scripts/`; inputs and reference fixtures live in `benchmarks/`. |

JSONL logs append during use and have no automatic rotation or age limit.
The application keeps active transcripts and the voice timing ring buffer in
session memory. Screenshots are saved locally in the configured screenshot
directory, by default `Pictures/NEON Screenshots` under the user profile.
Keep exported diagnostics and captures outside the repository. Review any
custom runtime paths against `.gitignore` before including files in a commit.

### Reproduce the offline benchmarks

```powershell
.\.venv\Scripts\python.exe -m scripts.benchmark_tool_registry
.\.venv\Scripts\python.exe -m scripts.benchmark_conversation_context
.\.venv\Scripts\python.exe -m scripts.benchmark_provider_recovery
.\.venv\Scripts\python.exe -m scripts.benchmark_live_performance --output benchmarks/results/offline-performance.json
```

The registry benchmark times a new cache fill, repeated warm retrieval,
local request serialization, and a complete mocked turn for 64 registered
tools and synthetic 208- and 500-tool registries. It traces Python allocations
in a separate pass for retained cache memory, cold fill peak, and warm
defensive-copy peak. These values exclude process RSS and native allocations.
The context and recovery benchmarks use synthetic prompts and mocked replies.
Payload bytes, estimated tokens, and fixture counters are local diagnostics.
Provider API latency and actual billed tokens require a separately authorized
live measurement. The end-to-end harness runs offline when used as shown.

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

The test suite uses a fresh directory under the Windows temporary directory and removes it at pytest shutdown. Test configuration, saved voice permissions, and other fixtures are isolated there. The pytest cache is disabled. If Windows denies access, run pytest under the intended account with a writable `TEMP` and `TMP`, outside any existing `pytest-of-*` directory. An explicit `--basetemp` overrides the automatic directory and is managed by pytest.

#### Updating the tool inventory

`tests/tool_inventory.json` records registry order, provider-visible order, complete declarations, capability mappings and dependencies, and authorization metadata. Workflow entries describe the dependencies for exposure and the registered tools that authorize their actions. The existing workflow tests exercise those rules through the agent.

Run `python -m scripts.update_tool_inventory` to check the inventory offline. For an intentional change, run `python -m scripts.update_tool_inventory --write` and review the JSON diff, including capability, permission, confirmation, and request-evidence changes. Add valid example arguments in `tests/test_permission_contract.py` when a new provider-visible tool needs them. Run the complete offline suite before committing the reviewed snapshot with the intentional change.

NEON validates quota-managed models on first use. Other configurations check
the selected model at startup. Use `/providers` to inspect local readiness.

## Optional providers

### Gemini 3.1 automatic model selection

With `GEMINI_MODEL=gemini-3.1-flash-lite`, the manager checks Gemini 3.1 Flash Lite,
3.5 Flash Lite and 3.8 Flash in that order on each new turn. Cross-provider consent
(`/auto on` or `LLM_FALLBACK_ENABLED=true`) also admits the configured OpenRouter and
Groq routes, in that order, subject to the provider allowlist. `/providers` shows
model-specific profile or credential problems. First use validates the model catalog.
Each tool continuation belongs to the model that issued its calls.

Set `LLM_QUOTA_PROFILES` to a single-line JSON object in the local environment.
Use the keys `gemini`, `gemini-3.5-flash-lite`, `gemini-3.8-flash`, `openrouter`
and `groq`. Every entry requires the exact `model`, a stable account/project `scope`,
and the booleans `free_tier_verified` and `tool_calling_verified`. Set these after
checking the account and model. All Gemini entries use the same project scope.
For example, this entry admits only the primary once its project has been verified:

```dotenv
LLM_QUOTA_PROFILES={"gemini":{"model":"gemini-3.1-flash-lite","scope":"my-free-project","free_tier_verified":true,"tool_calling_verified":true}}
```

The supplied Gemini dashboard limits are 15/15/5 RPM, 250,000 TPM per model
and 500/500/20 RPD. Default local RPM thresholds are 13/13/4. A profile can set
`rpm_threshold`; the dashboard and account limits still bound it. The default
`LLM_QUOTA_HEADROOM=0.10` leaves 10% of dashboard TPM and RPD unused. A lower
profile ceiling applies first when it is more restrictive. Gemini uses rolling
24-hour accounting by default. Enter any shared project restrictions in
`LLM_GEMINI_PROJECT_QUOTA` as JSON with the verified `rpm`, `tpm` or `rpd`.
SQLite checks project and model capacity inside the same dispatch transaction.

External profiles also need explicit account `rpm`, `tpm`, and `rpd`. Set Groq's
`daily_reset` to the verified `utc`, `pacific` or `rolling` policy. OpenRouter defaults
to the conservative rolling window. Set `context_tokens` and `payload_bytes` for
any smaller endpoint or account limits. OpenRouter checks the key's free tier,
budget, available daily requests when reported, endpoint pricing, context and tools.
Its daily balance at validation and subsequent locally recorded dispatches bound
usage. Groq Qwen is limited to 8,000 TPM or a lower configured value. The local
ledger sees traffic through clients sharing its file. Other applications can
consume provider capacity between account checks.

Typed requests start with a 20-second attempt, a 5-second connect limit and
a 30-second overall deadline by default. The manager keeps the latest 32
successful initial request durations separately for conversation, read-only
tools and desktop work. After five samples it uses twice the observed
90th-percentile duration. The simple and read-only floor defaults to 10 seconds
and the desktop floor uses the configured attempt timeout. The total deadline
and the 120-second attempt ceiling apply throughout. Voice also applies its
existing 10-second attempt and 18-second turn budgets.

Run the five-route simulation with `python -m scripts.provider_switch_stress`.
For optional manual account verification, `python -m scripts.provider_switch_stress --live-catalogs`
reads model and account metadata. Compare the returned availability with the free
plan and limits shown in each dashboard before attesting a profile. The separate
`--live` option prompts before sending two short Gemini requests and one Groq request.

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
`gemini,groq,openrouter`. NEON starts with the configured or manually selected
primary and checks the configured fallback order for eligible alternatives.
Gemini is the default primary. The displayed active provider is the one
that answered most recently. The primary is eligible again after cooldown.
Transient failures
normally trigger a 30-second cooldown, with a provider retry hint taking
precedence. Daily quotas without a usable retry hint receive a conservative
session cooldown. Provider order is independent of measured latency.

OpenRouter model fallback is separate and also starts off. Opt in with
`OPENROUTER_MODEL_FALLBACK_ENABLED=true` and list up to two explicit IDs in
`OPENROUTER_MODEL_FALLBACK_ORDER`, separated by commas. The configured NVIDIA
model is preferred when eligible. Each alternative is checked for zero
pricing, text, and tool calling before use. NEON tries a sibling model only
for a shared upstream rate limit, explicit overload, an unavailable model,
or a confirmed missing capability.
An account-wide or unspecified OpenRouter limit backs off from the whole
account. A safety refusal ends the turn, as does failure during a pinned
tool sequence. Cooldowns are held in session memory.

#### Provider timeouts and recovery

`LLM_CONNECT_TIMEOUT_SECONDS` defaults to 5, `LLM_ATTEMPT_TIMEOUT_SECONDS`
to 20, and `LLM_REQUEST_DEADLINE_SECONDS` to 30. A logical model request
shares its deadline across validation, retries, and fallback. Voice also
applies its existing, typically shorter, turn-wide budget. A synchronous
transport call may still need to unwind at its socket timeout. Late
responses are discarded and expiry stops new attempts.

Typed recovery uses exponential backoff with jitter and a base of
`LLM_RETRY_BACKOFF_SECONDS=0.5`. When `LLM_MAX_RETRIES` is unset, Gemini
allows two retries and Groq and OpenRouter allow one. Set it to zero to
disable adapter retries. A short `Retry-After` can delay an eligible
retry up to the `LLM_MAX_RETRY_AFTER_SECONDS` inline-wait limit, which
defaults to one second. A longer hint is used for route cooldown.
Recognized quota exhaustion, authentication errors, safety refusals,
and invalid requests stop inline retries. An explicitly reported missing
capability can use another authorized, compatible route.

Once a tool call and result are part of a continuation, it gets one attempt
on the original provider and upstream route. NEON retains observed outcomes
if that attempt fails. For streaming text, fallback can occur before any
text is shown. An interruption after text is shown ends the stream.
Diagnostics record attempt counts, elapsed time, error categories, retry
decisions, and fallback reasons using metadata.

Run `python -m scripts.benchmark_provider_recovery` for the offline timing
comparison, or `python -m pytest -q tests/test_provider_recovery.py
tests/test_llm_streaming.py tests/test_multi_provider.py` for mocked tests.
The after-action case should show one execution and zero alternate calls.
For an interactive check, use `/providers` and `/status` to confirm your
chosen routes, then cancel a tool-free voice request. Check that the turn
ends cleanly and that the diagnostics report attempts without prompt text.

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

Ask for free space on a local Windows drive, system uptime, or the processes
using the most resident memory or CPU. Process rankings cover up to 256
processes and report incomplete samples. Network readings include interface
link state, reported speed, and cumulative traffic without sending any network
probe or returning interface names or addresses.

Temperature tools report measured Celsius values only. On Windows, compatible
NVIDIA GPUs can report through their installed NVML driver. CPU readings and
other GPU readings depend on identified OS sensors. Unavailable temperature
sensors report unsupported.

## Local screenshots

Set `NEON_SCREENSHOT_DIRECTORY` to a local directory if you want a different
destination. The default is `Pictures/NEON Screenshots` under your home
directory. A screenshot is a verified BMP with a unique filename. The terminal
shows the absolute path and dimensions. Voice feedback omits the path.

For a manual check on an unlocked Windows desktop, start NEON and try “Take a
screenshot,” “Take a screenshot of all connected monitors,” and “Take a
screenshot of my second monitor.” Monitor 1 is the primary display. The
remaining displays are numbered by their physical desktop coordinates. Open
the files in Paint and check the dimensions and monitor layout. For a region,
try “Take a screenshot of region x=10 y=10 width=400 height=300.” Coordinates
are physical pixels and can be negative on secondary displays.

Bring Chrome forward and say “Chrome ka screenshot lo” in voice mode, or ask “Open Notepad
and take a screenshot of its window.” Window captures require an eligible,
unobstructed foreground window. If an app has multiple matching windows,
bring the intended window forward and request the active window. Screenshot
pixels and saved paths stay local. Screen captures use the Windows desktop
surface and are subject to its capture protection.

## Windows power and diagnostics

Ask for available or active power plans, or request a workstation lock. Sleep,
hibernate, shutdown, restart, sign-out, and power-plan changes require a new
typed request and confirmation. The preview identifies the operation and
explains the risk of interruption. Windows may reject a request because of
hardware support, session policies, or permissions. NEON does not request
elevation or force applications to close. Windows acceptance is reported
separately from verified completion.

Ask to open Command Prompt, Windows PowerShell, or the installed Microsoft
Windows Terminal app by name. Launches use the existing application
confirmation flow. The terminal diagnostic allowlist exposes only the Windows
version. It accepts an operation selector and returns the version number.
Process, CPU, memory, disk, and network readings still use the monitoring tools.

For a safe manual check, ask “Show my Windows version,” “Show available power
plans,” and “Show my active power plan.” To inspect a confirmation preview, ask
to restart or change a plan in typed chat and answer `n`. Verify the audit
records a denial and the current system state stays the same. A voice request
should ask you to repeat it in typed chat.

## Windows desktop control foundation

Typed chat and normal voice turns share the agent, tool registry, and executor.
The provider selects a registered tool. NEON validates its arguments, applies the
local permission policy, records the attempt, invokes the desktop service,
and audits the outcome. The result goes to the same provider for the reply.
Desktop services report verification based on observations from the host.
The executor supplies tool identity, outcome, error, and elapsed time.

`get_desktop_capabilities` is read-only and takes an empty JSON object (`{}`).
It reports the OS and Windows build, the process session's connection state,
read access to the input desktop, required native API availability, and whether
Python can locate the optional `win32api` module. The probe uses local Windows
APIs and needs no additional packages, configuration, elevation, or network
access. Normal chat still uses the configured provider and sends it the report.

| Status | Meaning |
| --- | --- |
| `implemented_available` | The capability was implemented and the report has evidence of its availability. |
| `implemented_unavailable` | The capability was implemented and a prerequisite is absent, such as Windows on a non-Windows host. |
| `not_implemented` | The capability is planned. |
| `unverified` | The available evidence was insufficient to establish readiness. |

The input desktop and session checks are separate. Windows can give a
disconnected process a desktop handle for use after reconnection. An active
session and a readable desktop provide prerequisite evidence. Each
action checks access and reports its own outcome.
[Microsoft OpenInputDesktop documentation](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-openinputdesktop)

Capability discovery and Windows application discovery and launch are implemented.
The capability report tracks application discovery and launch separately. A launch
is verified per attempt. The existing clock, battery, CPU, and memory tools
continue to work. Window discovery and control are available on an interactive
Windows desktop. Default playback volume, mute, and supported display brightness
are implemented. The report also tracks bounded file and folder discovery and
Windows shell handoff, plus local file creation, copying, moving, renaming,
and Recycle Bin operations. Mouse, keyboard, and clipboard controls are
implemented. Expanded monitoring, screenshots, power control, and approved
terminal commands are planned.

Read-only tools run without a confirmation prompt. With the default policy,
recognized low-risk applications can also launch after a direct request such
as **Open Calculator** or **Calculator kholo**. NEON independently checks
that the current request names one exact resolved target. External content,
prior turns, and partial matches grant no launch permission. An ambiguous
name needs clarification, for example **Open packaged Notepad** when the
package and a distinct Win32 target both exist.

Automatic launch applies to recognized package families or standard install
locations for familiar desktop apps. Unknown-risk apps and launches from an
elevated NEON session require confirmation. Restricted command hosts stay
excluded. Set `NEON_CONFIRM_ALL_APP_LAUNCHES=true` and restart to require
confirmation for every launch. Voice defers protected requests to typed chat
and keeps no pending launch. Retype the request in the terminal to receive a
20-second confirmation prompt. An expired, declined, or interrupted prompt
authorizes no action.

An authorized launch prints a local opening message and dispatches without
waiting for speech. Voice mode speaks the verified outcome once when spoken
replies are enabled. Cancellation is checked after authorization and before
dispatch, and equivalent arguments are guarded against
repeat execution within a turn. Audit entries contain the tool, execution ID,
and outcome. Arguments and report contents stay out of the tool log.

### Application discovery and launch

| Tool | Arguments |
| --- | --- |
| `find_application` | Required `query`. Optional `refresh`, `kind`, and `source`. |
| `list_installed_apps` | Optional `limit` from 1 to 8, default 5, and `refresh`. |
| `launch_application` | Required `app_id` from a unique name lookup. Optional `new_window` defaults to false. |
| `open_application` | Optional exact `query` copied from the current user's app name when natural wording needs semantic interpretation. NEON still resolves and authorizes the app locally. |

NEON reads the current user's and common Start Menu shortcuts, per-user and
machine App Paths and Windows application registrations, the current user's
Windows AppsFolder, and a small set of known installation locations. It searches
within those sources and caches the catalog in memory for five minutes.
Ask NEON to refresh discovery after installing or removing an app. Name
matching supports case-insensitive names and common aliases such as Chrome,
VS Code, and Calculator. Distinct targets with the same name are returned as
ambiguous. Ask for a source or app type when those distinguish the choices.
[Microsoft App Registration](https://learn.microsoft.com/en-us/windows/win32/shell/app-registration) · [Microsoft AppsFolder and app IDs](https://learn.microsoft.com/en-us/windows/configuration/store/find-aumid)

When Windows identifies Notepad entries as the same packaged app through the
package path or active app execution alias, NEON keeps the packaged target.
Distinct classic installations and entries with uncertain equivalence stay
separate. [Microsoft app execution alias documentation](https://learn.microsoft.com/en-us/windows/apps/desktop/modernize/desktop-to-uwp-extensions)

Only the bounded results requested by a tool are sent to the chat provider.
They contain display names, opaque IDs, app types, and source labels. File
paths, package activation strings, process IDs, and shortcut arguments stay
local. NEON prefers a name lookup for opening an app and reserves bounded
listing for explicit requests.

Direct launches normally use one successful model request, followed by local
discovery, authorization, terminal status, dispatch, verification and a local reply.
When fallback is enabled, a failed initial request can use an eligible
configured provider within the same voice AI budget. No provider continuation
is needed after dispatch, including an unverified result. If the older
discovery-first sequence times out before dispatch, NEON says no app was
launched and distinguishes a provider request timeout from an exhausted voice
AI budget. The existing defaults remain five seconds per provider attempt and
18 seconds for the shared voice AI budget.

Brave and Microsoft Edge are resolved through validated Windows registrations
and the catalog's aliases. Browser registrations are read from Windows, and
the app is launched using the validated executable without registry command
arguments. A registered per-user Brave or Edge executable can qualify for
low-risk launch when Windows verifies its Authenticode signature and expected
publisher using local trust data. Otherwise the existing confirmation policy
applies. [Microsoft browser registration](https://learn.microsoft.com/en-us/windows/desktop/shell/start-menu-reg) · [Microsoft Authenticode trust flags](https://learn.microsoft.com/en-us/windows/win32/api/wintrust/ns-wintrust-wintrust_data)

Try **Open Brave**, **Open Brave. B-R-A-V-E.**, or **Open Microsoft Edge**.
**Open browser** shows up to three installed browser choices without launching
anything. Reply with an offered name within 20 seconds. If NEON suggests a
single correction, a direct **Yes** also selects it. A clarification is
single-use and ends on cancellation, expiry, or unrelated input. NEON
rechecks the selected identifier and permission before launching.

Launch rechecks interactive desktop access. Win32 launch uses the validated
local executable with no command-line options. Windows must create a process
that stays running through a short observation interval to verify the launch.
Packaged launch uses Windows activation and requires the returned application
process ID. A launcher that yields to another process may return an unverified
outcome. An observed process or successful activation confirms the corresponding
launch evidence. Window visibility and application readiness need separate checks.
Shortcuts requiring arguments, network targets, scripts, and known command
hosts are skipped. Some portable apps and vendor launchers may be absent.
[Microsoft ActivateApplication documentation](https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/nf-shobjidl_core-iapplicationactivationmanager-activateapplication)

When the same validated executable or packaged app already has a suitable
window, **Open** focuses it and restores it if minimized. If several matching
windows exist and none is foreground, NEON asks which one to focus. Say
**Open a new Chrome window**, **Open a new Edge window**, or **Open a new Brave
window** to request a separate window on a recognized low-risk installation.
NEON supplies only the browser's fixed new-window option and verifies that a
distinct window appeared. Other apps may not support this workflow.

### Application and window management

| Tool | Arguments |
| --- | --- |
| `list_running_apps` | Optional exact application `query` and `limit` from 1 to 12, default 8. |
| `list_open_windows` | Optional exact application `query`, catalog `application_id`, `limit` from 1 to 12, and page `offset`. |
| `get_active_window` | Empty object. Returns the eligible foreground window when one can be observed. |
| `focus_window`, `minimize_window`, `maximize_window`, `restore_window`, `close_window` | Required `window_id` from discovery. |
| `show_desktop` | Empty object. Minimizes eligible app windows and checks the resulting state. |
| `manage_window` | Optional `action` and exact user-named `target`; NEON resolves the target to a current window locally. |

Window results contain application names, opaque IDs, foreground status, and
normal, minimized, or maximized state. Document titles, executable paths,
process IDs, and native handles stay local. Discovery skips owned dialogs,
tool windows, cloaked windows, and common shell surfaces. Process discovery is
bounded and can miss windows or apps Windows prevents NEON from inspecting.
The unfiltered first page starts with the eligible foreground window and
interleaves applications so a browser with several windows does not dominate
the list. Results include `total_windows` and `next_offset` when more are
available. App-specific lookups keep a stable order for numbered choices.
An untitled window can appear when Windows gives it a standard caption or
resize frame.

Direct requests to focus, minimize, maximize, restore, or show the desktop use
the low-risk policy. Closing requires typed confirmation. A spoken close
request returns a short instruction to reissue the request in the terminal.
NEON sends only the standard close request, so the app can show its own
save prompt. It verifies whether the original window disappeared. Focus is
verified by observing the actual foreground window, which Windows may deny.
[Microsoft foreground rules](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setforegroundwindow) · [Microsoft window lifecycle](https://learn.microsoft.com/en-us/windows/win32/winmsg/window-features)

When two windows match, choose the offered number within 20 seconds. The
selection is single-use and remains bound to the window observed during
discovery. Windows can replace handles, so NEON rechecks the handle,
process start time, thread, process, and window class before dispatch.

#### Manual window checks

Start typed chat with `python main.py` or voice mode with
`python main.py --voice`. Open a disposable Notepad window and try
**List open windows**, **What is the active window?**, **Minimize Notepad**,
**Switch to Notepad**, **Maximize Notepad**, and **Restore normal window size
of Notepad**. With two
windows, try **Focus Notepad**, then choose the offered number. Say
**Close Notepad** to verify that voice defers to typed confirmation, then test
denial and approval in typed chat. If the app shows a save prompt, handle it
yourself. Use **Show desktop** to verify that eligible windows are minimized.
An app that Windows refuses to foreground should produce an unverified result.

### Playback volume and display brightness

| Tool | Arguments |
| --- | --- |
| `get_volume`, `get_mute_status`, `mute_audio`, `unmute_audio` | Empty object. Uses the default Windows playback endpoint. |
| `set_volume` | `percent` from 0 to 100. |
| `adjust_volume` | `direction` of `increase` or `decrease` and optional `amount` from 0 to 100, default 10 percentage points. |
| `get_brightness` | Optional `monitor` selector. Lists displays when omitted. |
| `set_brightness` | `percent` from 0 to 100 and optional `monitor`. |
| `adjust_brightness` | `direction`, optional `amount` with the same bounds and default, and optional `monitor`. |

Volume and mute use the Windows Core Audio default multimedia playback endpoint.
Microphone settings are outside these tools. Brightness uses Windows WMI for
supported built-in panels and DXVA2 for compatible DDC/CI monitors. External
monitor support depends on the display, cable, dock, and display driver.
NEON can report unsupported monitors. If multiple displays match, specify a
number from the brightness list or repeat the request for a unique
`internal` or `external` display. Identical mirrored displays may be
unavailable for control.
[Microsoft Core Audio endpoint volume](https://learn.microsoft.com/en-us/windows/win32/api/endpointvolume/nn-endpointvolume-iaudioendpointvolume) · [Microsoft WMI brightness](https://learn.microsoft.com/en-us/windows/win32/wmicoreprov/wmimonitorbrightness) · [Microsoft monitor brightness API](https://learn.microsoft.com/en-us/windows/win32/api/highlevelmonitorconfigurationapi/nf-highlevelmonitorconfigurationapi-getmonitorbrightness)

The existing LLM interprets paraphrases into bounded structured tool plans;
NEON validates every schema before dispatch and runs at most four actions in
sequence. It rejects quoted, reported, negated, or unsupported plans, and
explicit numbers must agree with tool arguments. App and window plans must
name the target in the current user turn. Sensitive operations continue through
the existing confirmation policy. A short, single-use follow-up such as
**A little more** can refer to the last successfully changed volume or
brightness for up to 45 seconds; an unrelated turn consumes that context.

Direct requests use the low-risk permission policy. NEON reads the value back
after a change and reports unverified results if the endpoint changes or the
hardware does not confirm the setting. Relative changes clamp at the allowed
limits. `NEON_MIN_BRIGHTNESS` defaults to 10 and accepts 1 through 100. NEON
rounds to a supported hardware brightness step without selecting a step below
the floor. Muting can silence the spoken confirmation, so check the terminal
for the verified result.

Start with `python main.py` or `python main.py --voice`. Try **What's the
volume?**, **Set volume to 50%**, **Increase volume by 10%**, **Mute laptop**,
and **Unmute laptop**. Try **What's the brightness?**, **Brightness 60 percent
karo**, **Brightness badhao**, or **Brightness kam karo**. With more than one
display, repeat a change for the illustrated target, such as **Set brightness
to 60% on monitor 2**. Check the result against Windows Sound or Display
settings. If a monitor is unsupported, NEON should report it without changing
another display.

Semantic plans also support direct paraphrases and short sequences, for example
**Set brightness 60%**, **Brightness ko barao, jaada karo**, **Unmute volume
and change it to 80%**, **Set brightness to 60% and volume to 40%**, and
**Open Chrome and maximize it**. NEON validates the complete plan before its
first action, then reports each observed result. Cancellation prevents the
next action from starting.


### File and folder discovery

NEON searches the Windows known folders Desktop, Downloads, Documents,
Pictures, Videos, and Music. It can list fixed and removable local drives
and search an absolute local directory you name. Enclose a path in quotes
when it contains spaces or you want to add wording after it.

| Tool | Operation |
| --- | --- |
| `search_files` | Find partial filenames and filter by extension, file type, size in bytes, or local modification date. |
| `search_folders` | Find folders by partial name and modification date. |
| `list_directory` | List immediate entries in one directory, or show available local drives. |
| `get_file_info` | Show local metadata for a recent result. |
| `get_recent_files` | List recently modified files, with a 14-day default window and newest-first order. |
| `open_file` | Hand an eligible document or media result to its Windows file association. |
| `open_folder` | Ask Windows Explorer to show a named directory or a selected folder result. |

Searches rank exact names first, then prefix and partial matches. Numbered
results include enough relative location information to distinguish duplicate
names. Say **Show the next page** to continue the same search, **Open the
second one** to choose a displayed result, or **Show its details** to inspect
the selected result. Result context expires after 90 seconds and an unrelated
turn clears it. Paging repeats the bounded query, so directory changes can
shift the results.

The desktop plan can search and open a unique or explicitly newest result in
one model request. For example, try **Find my resume and open it**, **Open my
latest resume**, **Search for PDFs and open the newest one**, or **Show my
Downloads folder and list its files**. If results tie, the search is incomplete,
or the target is ambiguous, NEON asks you to choose a result or narrow the scope.
Local file details and full paths are not sent back to the model. Spoken results
summarize the outcome without reading filenames.

A search visits at most 4,000 entries and has a 1.5-second scan budget by
default. Adjust `NEON_FILE_SEARCH_MAX_ENTRIES` (50?20,000) and
`NEON_FILE_SEARCH_SECONDS` (0.1?5) if needed. Search depth defaults to five
levels below each root, with an eight-level ceiling and up to 20 results per
page. A Windows filesystem call already in progress can take longer than the
scan budget. Inaccessible, protected, and reparse-point entries are skipped.
Remote shares, mapped network drives, and cloud placeholders that Windows
exposes as reparse points are outside the search scope.

Opening requires a current request and a locally validated target. NEON
checks that a selected result still refers to the same Windows file or folder.
Executable files, scripts, installers, shortcuts, and credential files are
outside the opening scope. Windows shell acceptance does not verify that the
associated application displayed the document.

For a manual check, start `python main.py` or `python main.py --voice`. Put
disposable PDFs with the same name in two known folders, then try **Find my
resume and open it**, **Open the second one**, and **Show its details**.
Try **Desktop pe jo PDF hai woh dikhao**, **Find Java files modified
yesterday**, and **What drives are available?**. Check the terminal for
limited coverage and distinguish an accepted shell handoff from the
application visibly opening the result.


### File and folder management

| Tool | Operation | Permission |
| --- | --- | --- |
| `create_file` | Create one empty file in an existing directory. | Direct request with exact name and destination. |
| `create_folder` | Create one folder in an existing directory. | Direct request with exact name and destination. |
| `copy_item` | Copy selected files or directory trees. | Direct request for a non-overwriting copy. Replacing a file requires typed confirmation. |
| `move_item` | Move selected files or folders within a volume. | Typed confirmation. |
| `rename_item` | Change one selected file or folder name. | Typed confirmation. |
| `delete_item` | Send selected items to the Windows Recycle Bin. | Typed confirmation. |

Use discovery results as sources. For example, say **Find my resume and
copy it to Documents**, **Rename this folder to College Work**, or **Move
these selected PDFs into my Notes folder** after listing the PDFs. An
operation can select one item, explicit result numbers, or up to eight
items from a complete result page. Directory scope and names come from the
current request. Missing names, ambiguous results, and ambiguous destination
folders need clarification. For example, **Downloads mein ek folder banao**
needs a folder name.

NEON previews the exact local sources and destinations before any required
confirmation. A voice request that needs approval presents the preview in
the terminal and asks you to repeat the request there. A rejected or failed
mutation stops the remaining plan steps. Completed changes are reported
individually, and cancellation stops work at the next checkpoint. A native
operation already submitted to Windows can finish before cancellation takes
effect.

Creates, moves, and renames refuse name collisions. A copy can replace an
ordinary file after an explicit overwrite request and confirmation. It retains
the previous file next to the destination under a **NEON backup** name.
Directory copies do not merge existing trees. Copies are staged before
publication and copy ordinary file data rather than ACLs or alternate data
streams. Each tree is capped at 1,000 entries and each copied item at 256 MiB
of file data. Protected entries, reparse points, and hard-linked files block
the operation. Case-only renames, cross-volume moves, and Recycle Bin handoff
on removable drives are outside the current scope.

**Manual acceptance.** Use disposable files and folders. Verify that
**Create a folder called Projects on my Desktop** succeeds, and that
repeating it reports a collision. Try **Downloads mein Assignments folder
banao** and **Find my resume and copy it to Documents**. For a copy
collision, verify the original stays intact unless you request replacement
and approve the preview. Then verify the backup. Decline a rename or move
once, then approve it and verify the destination in Explorer. In voice mode,
verify that a deletion request shows a terminal preview without executing.
Repeat the request in the terminal, approve it, then verify the item in the
Recycle Bin and restore it.

### Manual verification

Start typed chat from PowerShell.

```powershell
.\.venv\Scripts\python.exe main.py
```

Enter `/tools`, try **Find Notepad**, then ask **Open Calculator**. With
the default policy on a normal Windows session, an eligible app should show
an opening message, then a launch outcome. Enter `/exit` before voice mode.

```powershell
.\.venv\Scripts\python.exe main.py --voice
```

With microphone and transcription access already configured, press F8 and say
**NEON, Calculator kholo.** With spoken replies enabled, listen for one
result after the app opens. Run `/voice perf last`
for STT, model request count and time, discovery, permission, dispatch,
verification, and final speech. Compare cold and warm turns using
**Estimated speech end to playback start**. The target is 3–5 seconds under
normal conditions. This uses software playback timing and needs a live run
to assess performance. The trace shows Windows dispatch and first playback
on the same elapsed-time clock. The broad **AI processing**
timer includes local discovery, permission checks, dispatch,
and verification. Compare it with the narrower **LLM requests** timer.
If a short utterance is mistranscribed, try a full
command with the exact app name and use `/voice stt language en`, `hi`,
`hinglish`, or `auto` as appropriate. NEON leaves uncertain app names
unresolved.

Use `/voice stt last` to view the most recent raw transcript and the normalized
form when they differ. This diagnostic keeps one transcript in memory and
saves no audio. Use `/voice stt benchmark auto en hi hinglish` to compare all
four modes on a single recording with explicit upload approval. Optional
`NEON_STT_HINTS_ENABLED=true` adds a short, fixed set of app spellings.

To test protected launches, start NEON with confirmation
required for the current PowerShell session.

```powershell
$env:NEON_CONFIRM_ALL_APP_LAUNCHES = 'true'
.\.venv\Scripts\python.exe main.py --voice
```

Repeat the voice request and verify that NEON asks you to type it without
waiting. Type **Open Calculator**, let the prompt expire, then repeat and
enter `n`. Neither attempt should launch Calculator. Repeat with `y` to
test approval. After exiting NEON, clear the PowerShell override.

```powershell
Remove-Item Env:NEON_CONFIRM_ALL_APP_LAUNCHES
Get-Content .\logs\tool-executions.jsonl -Tail 30 | Select-String 'find_application|launch_application'
```

```powershell
Get-Content .\logs\tool-executions.jsonl -Tail 30 | Select-String 'find_application|list_installed_apps|launch_application'
```

Expect `denied` after declining or expiry. Authorized attempts have a `started` record and
a matching `succeeded`, `unverified`, or `failed` outcome. Ask **What desktop
capabilities do you have?** to see the latest discovery and launch evidence.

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

The microphone opens for explicit capture commands and authorized wake listening while voice is enabled. `/voice test` is local-only, including when cloud transcription is authorized. NEON holds PCM in memory and releases its buffers afterward. The microphone is available through the voice commands and stays outside the LLM tool registry.

## Speech-to-text

The voice package validates the recording locally, then passes it to a provider-independent speech-to-text interface. The Groq adapter sends one in-memory WAV over HTTPS and returns the transcript, model, language preference, audio duration, and measured request latency. The transcript is displayed in the terminal. Chat and tool execution still use typed messages and the existing conversational provider. Speech output is available separately through explicit TTS commands.

### Groq setup and privacy

1. In Groq Console, select the organization and project associated with your API key. Verify that the organization is on the **Free** plan under **Settings → Billing** and that the model is available within its **Limits** and model permissions. Both supported Whisper models appear in Groq's Free-plan table. Check the Console for your organization's actual quotas. [Groq billing FAQ](https://console.groq.com/docs/billing-faqs) · [Rate limits](https://console.groq.com/docs/rate-limits) · [Model permissions](https://console.groq.com/docs/model-permissions)
2. Use the existing `GROQ_API_KEY` in your local `.env`. Set `NEON_STT_CLOUD_ENABLED=true` and restart NEON. Keep your existing `LLM_PROVIDER` and chat model. Groq chat's `GROQ_FREE_TIER_CONFIRMED` setting is separate from STT consent.
3. In NEON, run `/voice on` and `/voice stt on`. Answer yes to both the Free-plan confirmation and the audio-upload prompt. Use `/voice trust on` if you want to save these choices across restarts. `/voice stt off` and `/voice off` revoke the corresponding saved and active grants.

NEON relies on your Free-plan confirmation because an API key does not establish billing status. NEON cannot guarantee zero cost when organization billing is managed externally. It never upgrades the account, enables billing, retries an upload, or falls back to another model or provider for STT.

Authorized cloud transcription sends microphone audio to Groq. NEON creates no audio files and logs no audio, credentials, provider response bodies, or transcripts. Groq's retention policy and the organization's data controls govern audio and transcripts after upload. Use a direct HTTPS connection that can reach `api.groq.com`. The STT client does not use environment-configured HTTP proxies. [Groq data controls and retention](https://console.groq.com/docs/your-data)

#### Isolate a transcription failure

Run either capture mode in PowerShell. The diagnostic opens the microphone for one capture after Free-plan confirmation and upload approval. It requires `NEON_STT_CLOUD_ENABLED` and a configured Groq key. It bypasses conversation and speech playback and reports success without displaying the transcript.

```powershell
.\.venv\Scripts\python.exe -m neon.voice.stt.diagnostic --mode fixed
.\.venv\Scripts\python.exe -m neon.voice.stt.diagnostic --mode vad
```

The report includes WAV format and size, time spent in DNS and TCP connect combined, TLS handshake, multipart upload, response headers and body, HTTP status when received, and the transport error class on failure. DNS is included in the TCP connection measurement because the synchronous transport does not expose a separate DNS event. The response-header time includes waiting on Groq and network transit. Missing phases may indicate an early failure or unavailable transport events. During regular voice turns, `/voice perf last` includes these details when voice performance profiling is enabled.

`/voice stt status` shows the effective timeout settings. `NEON_STT_TIMEOUT_SECONDS` defaults to 20 seconds. HTTPX uses the smaller of that value and 5 seconds for each TCP connect and TLS operation, and the full value for read and write inactivity and pool acquisition. System DNS and multiple address attempts can affect observed connection time. NEON checks the elapsed response budget when body reads yield and when the body ends. A blocked operation can run past that budget before returning, and capture time is separate. Each transcription uses one direct HTTPS request with zero retries. The interactive session can reuse one connection between authorized turns and discards its client after a transport failure, consent revocation, or shutdown. The standalone diagnostic closes its client after the request. [HTTPX timeout semantics](https://www.python-httpx.org/advanced/timeouts/) [HTTPX transport tracing](https://www.python-httpx.org/advanced/extensions/#trace)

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

## Text-to-speech

Speech output uses its own provider, language preference, and session consent. `/voice speak` and `/voice tts test` are speech-only. The `/voice ask` workflow below can also speak its answer. While a speech job is active, finish or stop it before starting a microphone recording.

| Provider | Operation | Controls and availability |
| --- | --- | --- |
| `edge` | Microsoft Edge online speech through the unofficial `edge-tts` client | Rate, volume and pitch. Discovers voices from the service. The endpoint can change, throttle or become unavailable. NEON uses no paid API or subscription, and access and usage conditions depend on the service. |
| `sapi` | Windows SAPI desktop synthesis and playback | Rate and volume. Works offline with installed Microsoft desktop voices. The Windows Narrator and SAPI voice lists can differ. |

Edge returns MP3 in memory. NEON decodes bounded PCM in chunks with miniaudio and plays it through the existing sounddevice library. Python's `winsound` does not support asynchronous playback from a memory buffer. SAPI speaks plain text directly through COM on the worker thread. Both routes avoid temporary audio files and use one managed job at a time. [edge-tts package, LGPLv3](https://pypi.org/project/edge-tts/7.3.1/) · [miniaudio package, MIT](https://pypi.org/project/miniaudio/1.73/) · [pywin32 package, PSF license](https://pypi.org/project/pywin32/312/) · [Python winsound documentation](https://docs.python.org/3.12/library/winsound.html)

### Setup and configuration

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe main.py
```

| Setting | Default | Accepted values |
| --- | --- | --- |
| `NEON_TTS_ENABLED` | `false` | Initial enabled state. Use `/voice tts on` to enable it for the session. |
| `NEON_TTS_PROVIDER` | `edge` | `edge` or `sapi`. |
| `NEON_TTS_CLOUD_ENABLED` | `false` | Permits requesting online TTS consent. Restart after a change. |
| `NEON_TTS_LANGUAGE` | `auto` | `auto`, `en`, `hi`, or `hinglish`. |
| `NEON_TTS_VOICE` | `auto` | `auto` or an ID from the provider's voice list. |
| `NEON_TTS_VOICE_EN` | `en-GB-SoniaNeural` | Edge voice for English replies. |
| `NEON_TTS_VOICE_HI` | `hi-IN-SwaraNeural` | Edge voice for Hindi replies. |
| `NEON_TTS_VOICE_HINGLISH` | `hi-IN-SwaraNeural` | Edge voice for Hinglish replies. |
| `NEON_TTS_RATE` | `0` | Integer from -50 to 50. Edge uses a percentage change. SAPI rounds to desktop rate steps, roughly one step per 10 points. |
| `NEON_TTS_VOLUME` | `100` | Integer from 0 (mute) to 100 (provider baseline). |
| `NEON_TTS_PITCH` | `0` | Integer from -50 to 50 Hz for Edge. Use 0 with SAPI. |
| `NEON_TTS_TIMEOUT_SECONDS` | `20` | Edge network budget in whole seconds from 1 to 60. |
| `NEON_TTS_OFFLINE_FALLBACK_ENABLED` | `false` | Allows an authorized Edge synthesis failure to try local SAPI if pitch is 0. |

For online speech, set `NEON_TTS_CLOUD_ENABLED=true` in your local `.env`, restart, and approve the separate permission at `/voice tts on`. Microsoft Edge's online speech service receives the text you ask NEON to speak. Internet access is required, and service availability and usage conditions may change. STT approval does not authorize TTS. `/voice tts off`, `/voice off`, changing provider, and exiting revoke approval. NEON does not log spoken text or save synthesized audio, and rejects text containing configured API keys or obvious credential assignments. Cancellation cannot recall text the service has already received.

Fallback is disabled unless explicitly configured. It runs only after an authorized online synthesis failure and uses automatic SAPI voice selection. A missing permission, an invalid voice ID, a playback error, or a cancellation does not cause fallback. SAPI never falls forward to Edge. Without an installed desktop voice matching the language, choose another available language or install and discover a matching voice. [Microsoft Windows voice installation guide](https://support.microsoft.com/en-us/accessibility/windows/narrator/appendix-a-supported-languages-and-voices)

### Commands and voice discovery

| Command | Behavior |
| --- | --- |
| `/voice tts help` | Lists controls. |
| `/voice tts on` / `/voice tts off` | Enables or disables speech output. Edge requests consent when needed. |
| `/voice tts status` / `/voice tts providers` | Shows settings, authorization, job status, and provider capabilities without a network request. |
| `/voice tts voices` | Lists IDs, voice names, locales, and genders when available. Edge discovery requires consent and internet. |
| `/voice tts provider edge` / `/voice tts provider sapi` | Switches provider and resets voice selection to `auto`. |
| `/voice tts language en` / `hi` / `hinglish` / `auto` | Sets the voice-selection preference. |
| `/voice tts voice auto` / `/voice tts voice <voice-id>` | Uses automatic selection or an exact discovered voice ID. |
| `/voice tts rate <value>` / `volume <value>` / `pitch <value>` | Changes the speech controls for the session. |
| `/voice tts test` / `/voice speak <text>` | Speaks the selected language sample or up to 600 characters of supplied text. |
| `/voice tts stop` | Cancels the active speech or voice-discovery job. |

Automatic selection prefers discovered Indian English or Hindi voices and uses Devanagari as the deciding signal in `auto`. Try `en-IN-PrabhatNeural` or `en-IN-NeerjaNeural` for English and `hi-IN-MadhurNeural` or `hi-IN-SwaraNeural` for Hindi if they appear in the live list. In `hinglish`, NEON prefers a discovered Indic multilingual voice and otherwise selects by script. It passes Roman and Devanagari input without translating or respelling names or commands. Romanized Hindi, proper names, and code-switching can be mispronounced. Voice inventory is service- or machine-dependent and natural Hinglish playback still requires listening tests. [Microsoft voice catalog](https://learn.microsoft.com/en-us/azure/ai-services/Speech-Service/language-support)

### Manual verification and troubleshooting

After starting NEON, enter these at the NEON prompt. Wait for each speech job to finish before starting the next.

```text
/voice tts provider edge
/voice tts on
/voice tts voices
/voice tts language en
/voice speak Hello, I am Neon, your personal AI assistant. How can I help you today?
/voice tts language hi
/voice speak नमस्ते, मैं नियोन हूँ। मैं आपकी सहायता कैसे कर सकता हूँ?
/voice tts language hinglish
/voice speak Hello, main Neon hoon. Aaj main aapki kya help kar sakta hoon?
/voice speak Maine Visual Studio Code open kar diya hai. Aapka Python project ready hai.
```

1. Select a male and female ID from the live list using `/voice tts voice <voice-id>` and repeat `/voice tts test`. Try `/voice tts rate -20`, `/voice tts volume 60`, and `/voice tts pitch -10` on Edge. Restore rate and pitch to 0 and volume to 100 afterward.
2. Start a longer `/voice speak` sample and immediately enter `/voice tts stop`. A second speech command while the first job is active should report that TTS is busy. Ctrl+C at the prompt exits NEON and requests cancellation. A native audio driver or COM call may take time to return. Already-buffered samples may still be audible briefly, and background diagnostics can appear while typing.
3. With Edge authorized, disconnect from the network yourself and run `/voice tts test`. With fallback disabled, expect a service or timeout error. To test fallback, first set `NEON_TTS_OFFLINE_FALLBACK_ENABLED=true`, restart and authorize Edge, then repeat with English and pitch 0. The terminal should identify the SAPI fallback if an English desktop voice is installed.
4. While still offline, run `/voice tts pitch 0`, `/voice tts provider sapi`, `/voice tts language en`, `/voice tts voices`, `/voice tts on`, and `/voice tts test`. SAPI should speak through a discovered desktop voice without a cloud prompt. If speech is inaudible, verify the default Windows output device and mixer volume.
5. Reconnect, switch back to Edge, authorize, then run `/voice tts off` and `/voice tts status`. Verify cloud authorization is **No** and a new `/voice speak` request is blocked until enabled and authorized again. Repeat with `/voice off` to check both TTS and STT authorization are cleared.

Completion reports text preparation, playback, and total times measured with a monotonic clock. Edge also reports synthesis completion and time to first received MP3 audio. Streaming adds first decoded PCM, software playback start, first PCM delivered to the output callback, and underruns. With SAPI, synthesis and playback are coupled, so NEON reports their combined playback interval.

### Streaming Edge playback

Edge streaming is enabled by default (`NEON_TTS_STREAMING_ENABLED=true`). `NEON_TTS_PREBUFFER_MS` defaults to 120 and accepts 50–1000 milliseconds. The Edge network worker feeds one continuous MP3 decoder using reads of up to 512 bytes. PCM is transferred in 10 ms blocks, with backpressure on both queues. Playback begins once the target amount of valid PCM is available. On underrun, the callback supplies silence and waits for the prebuffer to refill or decoding to finish. A network failure after a playback attempt stops playback without replay. The existing optional offline fallback applies to eligible failures before playback.

The first network packet, first decoded PCM, software playback start, and first PCM handed to PortAudio are separate events. They do not measure acoustic onset. All streaming milestones use the start of Edge synthesis as their origin. Synthesis completion is when NEON finishes consuming the audio stream, so it can include local backpressure. Playback and synthesis durations can overlap. [miniaudio streaming API](https://github.com/irmen/pyminiaudio)

To compare both modes without editing `.env`, run this in PowerShell:

```powershell
$env:NEON_TTS_STREAMING_ENABLED = 'false'
.\.venv\Scripts\python.exe main.py
```

At the NEON prompt, authorize Edge with `/voice tts on`, then enter the following. Use the same configured voice, rate, pitch and volume in both runs. Exit after playback.

```text
/voice tts status
/voice speak Hello, I am Neon. This sentence is long enough to compare how early playback starts while the rest of the response is still being synthesized.
/exit
```

Then repeat the same NEON commands after starting the streaming run:

```powershell
$env:NEON_TTS_STREAMING_ENABLED = 'true'
$env:NEON_TTS_PREBUFFER_MS = '180'
.\.venv\Scripts\python.exe main.py
```

Compare synthesis and total time. Buffered mode plays after synthesis completes. Streaming mode reports the measured playback-start milestone and whether it preceded synthesis completion. Very short clips or slower decoding can finish synthesis first. Test cancellation with `/voice tts stop` while playback is active. After comparison, clear the PowerShell overrides:

```powershell
Remove-Item Env:NEON_TTS_STREAMING_ENABLED, Env:NEON_TTS_PREBUFFER_MS
```

## Single-turn voice conversations

`/voice ask` starts one bounded microphone recording, checks the audio and amplitude, runs the configured STT provider and existing Hinglish normalization, and displays what NEON recognized. It then sends that text through the same agent used for typed input. The agent uses the same session history, current provider and model, routing policy, and registered tools. Tools that require approval still ask for a typed answer. A spoken “yes” is part of the transcript and cannot authorize a tool.

NEON displays the full answer before preparing one optional spoken reply. A turn-specific instruction asks the agent for a concise, professional answer in the user's language, with feminine Hindi or Hinglish grammar where natural. Local formatting removes fenced code and raw URLs from speech, keeps numbers and units, and directs you to the terminal when details are omitted. It makes no extra model request. The spoken version does not add anything to history. Use `/clear` to clear shared conversation context.

| Command | Behavior |
| --- | --- |
| `/voice ask` | Records one question, submits the transcript to the active chat provider, and displays the answer. Speaks it when replies and TTS are enabled and authorized. |
| `/voice pipeline status` | Shows the active stage, providers, authorization, and the last outcome and available timings. |
| `/voice reply on` / `/voice reply off` | Controls speech for voice replies only. Turning replies off stops a pending reply. |
| `/voice pipeline stop` | Stops the current spoken reply. `/voice tts stop` also stops reply playback. |

| Setting | Default | Behavior |
| --- | --- | --- |
| `NEON_VOICE_REPLY_ENABLED` | `true` | Initial spoken-reply preference for `/voice ask`. |
| `NEON_VOICE_SPOKEN_MAX_CHARS` | `600` | 80–600 characters, including any omission notice, within the existing TTS limit. |
| `NEON_VOICE_PIPELINE_DIAGNOSTICS` | `true` | Prints stage timings after completion and in pipeline status. |

With `NEON_TTS_VOICE=auto`, Edge replies use Sonia for English and Swara for Hindi and Hinglish by default. NEON honors explicit language requests, otherwise uses the current question's detected language and falls back to the reply when the question is unclear. Each streamed reply keeps the voice chosen for its first spoken segment. Use `NEON_TTS_VOICE_EN`, `NEON_TTS_VOICE_HI`, and `NEON_TTS_VOICE_HINGLISH` to change the defaults. Verified battery, RAM, CPU, and local-clock readings use the same language for direct answers and recovery, with Roman script for Hinglish in the terminal.

A specific voice set in `NEON_TTS_VOICE` or `/voice tts voice <voice-id>` applies across languages. `/voice tts voice auto` clears that override for the session. With trusted mode enabled, the command saves the choice for the current provider and restores it at startup, including when `.env` still names a specific voice. `/voice tts status` and `/voice perf last` show the detected query and response languages, selected voice, selection reason, and manual override status. The completion message reports the voice that played.

For example, this configuration uses Sonia for every reply.

```ini
NEON_TTS_PROVIDER=edge
NEON_TTS_VOICE=en-GB-SoniaNeural
NEON_TTS_LANGUAGE=en
NEON_TTS_RATE=-5
NEON_TTS_PITCH=0
NEON_TTS_VOLUME=100
```

Microphone recording, Groq STT consent and Free-plan confirmation, existing chat provider configuration, and Edge TTS consent remain separate. `/voice ask` grants no permissions. On a voice turn, Groq receives the microphone clip and the active chat provider receives the transcript with the usual conversation context. Configured chat fallback can send context to another permitted chat provider. Edge receives only the prepared spoken answer when authorized. NEON does not write voice audio to disk or put the transcript or spoken answer in pipeline logs. Provider retention rules still apply to data sent to their services.

Recording, STT and agent processing run synchronously. Ctrl+C can cancel capture and interrupt synchronous processing when the OS and client return control. A prior upload or completed tool action is unaffected. Speech runs on the existing background worker, so the prompt can accept stop commands while the pipeline reports synthesizing or speaking. If TTS fails or permission is missing, the text answer remains available. NEON waits for the worker's playback result before marking the interaction complete. It does not start another recording.

Timings come from a monotonic clock. STT and normalization are reported separately when normalization was measured. Agent processing includes tool execution and approval time. Edge playback can overlap synthesis in streaming mode. SAPI combines synthesis and playback, and acoustic speaker onset is unavailable. Total is measured from the start of the interaction through completion or cleanup.

### Manual verification

Start NEON in PowerShell with `.\.venv\Scripts\python.exe main.py`. For cloud testing, configure the selected chat provider, set `NEON_STT_CLOUD_ENABLED=true` and `NEON_TTS_CLOUD_ENABLED=true` locally, and verify the Groq organization is on the Free plan. At the NEON prompt, run:

```text
/voice on
/voice stt on
/voice tts on
/voice tts voice en-GB-SoniaNeural
/voice tts rate -5
/voice reply on
/voice pipeline status
/voice ask
```

Wait for the recording notice before speaking. Use a fresh `/voice ask` for each case.

| Check | Input and expected behavior |
| --- | --- |
| Conversation | Say “Hello NEON, how are you?” and verify the transcript, AI answer, and Sonia playback. |
| Battery and RAM | Ask “What is my laptop battery percentage?” and “How much RAM is available?” Compare returned values with current system readings. |
| Hindi and Hinglish | With `/voice tts voice auto`, ask “अभी कितना समय हुआ है?” and “NEON mere laptop ki battery kitni hai?” Swara is the default for both. |
| Shared context | Type “My favorite programming language is Java.” Then ask by voice what your favorite programming language is. A typed follow-up should also see the spoken turn. |
| Silence | Remain quiet. A low-signal clip is rejected locally before upload, chat, or speech. |
| Text-only reply | Run `/voice reply off`, then ask by voice. Check that the text answer appears without speech. |
| Revoked TTS | Run `/voice reply on` and `/voice tts off`, then ask by voice. Check that the answer appears and speech is skipped. |
| Capture cancellation | Press Ctrl+C during recording. Check that the turn stops without STT, chat, or TTS. |
| Playback cancellation | Reauthorize TTS, ask by voice, and run `/voice tts stop` while synthesis or playback is active. Check that the displayed answer remains and the turn is not replayed. |
| Text regression | Type a normal question and verify the existing text-only behavior. |

## Voice performance and recognition benchmarks

In ten user-reported live turns, median total latency was **36.06 s** (18.27–58.34 s). Recording was consistently about 5.5 s. AI processing had a 9.07 s median and reached 38.33 s. STT reached 12.94 s, and complete Edge synthesis reached 19.74 s. These measurements identify where time was spent, but do not identify the causes of slow individual requests. Tool continuations depend on their tool results, and the chat adapters already reuse their clients. This stage keeps existing retries, fallback, context limits, and model settings. It reuses the validated in-memory WAV across benchmark requests.

### Performance commands and definitions

Use `/voice perf status` to check whether detailed profiling is enabled, `/voice perf last` for the last turn, `/voice perf summary` for a bounded session summary, and `/voice perf reset` to clear the retained samples. These commands are local. The history stores stage names, timings, counts, provider/model information and safe outcomes in memory. It stores no transcript, answer, audio, credentials, tool arguments, or model payloads.

- **Audio and STT** report capture wall time, captured PCM duration/size/format, signal metrics, microphone setup and close, WAV preparation, HTTP duration, JSON parsing, and normalization. HTTP timing includes connection, upload and response without estimating separate network phases.
- **AI** distinguishes agent rounds, generation attempts observed at the provider adapter, provider route attempts and retries, tool calls and handler time, and typed confirmation. The first round reports its tool call count, and later rounds appear separately. Token counts appear only when the provider returns them. SDK timings cover the SDK call boundary. Tool and permission spans are nested within AI time.
- **TTS** reports worker scheduling, provider/voice setup, synthesis and first network audio when available, decoding, stream opening, and playback. For Edge, the recording-end and interaction-start proxies end when the output stream has started. The first PCM delivery event measures the callback receiving its first buffer relative to the stream-start request. Neither is physical audible onset. For SAPI, the submission interval is observable but separate playback onset and first PCM are unavailable.
- **Summary** counts retained completed, failed, and cancelled turns. Latency averages include completed turns only and exclude missing stages. P95 uses nearest rank once 20 completed turns are retained. Detailed spans overlap and should not be added together.

| Setting | Default | Behavior |
| --- | --- | --- |
| `NEON_VOICE_PERF_ENABLED` | `true` | Enables detailed, session-only profiling for `/voice ask`. |
| `NEON_VOICE_PERF_HISTORY_SIZE` | `50` | Keeps 1–50 completed or interrupted interactions. |
| `NEON_STT_HINTS_ENABLED` | `false` | Adds a short static spelling list via Groq's documented transcription prompt. |
| `NEON_VOICE_CONCISE_REPLIES` | `true` | Prefers one or two sentences for simple voice turns. Complex answers and qualifications can remain detailed. |

The voice instruction prioritizes an explicit language request, then the language of the current message, even when the previous turn used a different language. Hinglish stays Roman in the terminal. For speech, the local formatter converts recognized Roman Hindi words into Devanagari while preserving other words, amounts, and units. Verified battery, RAM, CPU, and local-clock results have local spoken phrasing in all three languages. The terminal retains the structured reading. The formatter keeps charging separate from AC connection, uses available memory in gibibytes, and adds no missing values. A known transcription hint echo ends the voice turn before chat. The voice agent exposes the local clock only when it recognizes a time or date request.

### Compare STT modes on the same recording

After starting NEON with `.\.venv\Scripts\python.exe main.py`, enable recording and authorize STT through `/voice stt on`. Run one benchmark at a time and explicitly approve the disclosed uploads. The default comparison is `auto en`. Choose two to four distinct modes. Every run sends one in-memory clip once per mode, sequentially, to the same Groq model and consumes the organization's quota. The benchmark calls neither chat nor TTS. Ctrl+C stops the remaining comparisons when control returns. Requests already sent are unaffected.

```text
/voice stt benchmark auto en hinglish
/voice stt benchmark auto hinglish
/voice stt benchmark auto hi
```

`en` and `hi` send those explicit codes. `auto` omits the language field and preserves the provider transcript. `hinglish` also omits the field, adds Roman-script style guidance, and uses the existing local transliteration. Optional spelling hints are fixed, short, and contain no conversation history. They may bias recognition and are not required terms. The only additional name correction is for a small set of NEON sound-alikes in a direct greeting such as “Hello Niyan, how are you?” in explicit modes. Original output is retained. Unrelated names and ambiguous phrases stay unchanged. [Groq transcription guidance](https://console.groq.com/docs/speech-to-text)

Compare original and normalized text, technical terms, latency, and meaning. Spelling and writing-script differences alone are not evidence of a recognition error. No WER is computed across scripts. Check `/voice devices` and `/voice test` for the intended input, sample rate, RMS and clipping. Start speaking after the recording notice and leave time for the final word. These checks do not determine whether silence, device selection, language selection, or the provider caused a particular prior misrecognition.

| Language | Phrases |
| --- | --- |
| English | Hello NEON, how are you today? · What is my laptop battery percentage? · How much RAM is available? · What is my current CPU usage? · What is my favorite programming language? |
| Hinglish | NEON mere laptop ki battery kitni hai? · Mere laptop mein kitni RAM available hai? · CPU usage kitna hai? · Mujhe Java programming ke baare mein batao. |
| Hindi | मेरे लैपटॉप की बैटरी कितनी है? · मेरे कंप्यूटर में कितनी मेमोरी उपलब्ध है? · आज कितने बजे हैं? |

For end-to-end profiling, use `/voice ask` for a greeting and each battery, RAM and CPU question. After playback, inspect `/voice perf last` for generation attempts, tool and confirmation spans, and the recording-to-playback proxy. Type “My favorite programming language is Java” and ask by voice in English to check shared context and response language. Compare `/voice perf summary` to the retained turns, then verify that the performance commands neither contact providers nor reveal what was said.

Voice conversation capture uses local endpoint detection by default. Use fresh live comparisons to assess latency because provider behavior and network conditions vary.

### Tool-free LLM and TTS streaming

`/voice ask --no-tools` streams a single conversational answer to the terminal as text deltas arrive. Gemini uses the Google SDK's text stream. Groq and OpenRouter use their chat completion event streams. OpenRouter retains its existing verified free-route restrictions. Typed chat and ordinary `/voice ask` keep the existing path, including native tool calls, typed approvals and verified-reading recovery. Structured output and native tool-call deltas are intentionally kept on the buffered path. The tool-free stream publishes no tool schemas and rejects any unsolicited tool call.

Authorized streaming Edge can speak while the model is still generating. NEON waits for a complete opening sentence with enough text to sound natural, then uses at most one additional synthesis request for the remaining answer. The two segments share the existing speech worker and spoken character limit. Very short answers, answers without a suitable sentence boundary, and some Markdown-heavy answers can wait until completion. SAPI or buffered Edge can speak after generation. The full generated answer appears in the terminal, and only a completed response enters conversation history. There may be a short gap between the two Edge requests.

Ctrl+C during model generation closes the stream and stops queued speech once the synchronous client returns control. Use `/voice tts stop` or `/voice pipeline stop` after the CLI prompt returns. The router can use existing fallback before any text is exposed. Once text is exposed, a failure stops the turn without retrying or replaying the partial answer. Already delivered text and audio cannot be recalled.

`/voice perf last` records first provider text delta where available, first exposed text, first speakable sentence, model completion, first PCM from the LLM start, the measured intersection of generation with the first playback segment, and total turn time. The first PCM timestamp is a software callback milestone. Providers expose chunks of text and may group tokens together, so it is measured as a first text delta rather than an individual model-token timestamp.

Start NEON with `.\.venv\Scripts\python.exe main.py`, authorize your configured voice services, and try this at the NEON prompt:

```text
/voice on
/voice stt on
/voice tts on
/voice ask --no-tools
```

Ask “In two sentences, explain why the night sky looks different in summer and winter.” After playback, run `/voice perf last`. A first PCM time earlier than model completion shows overlap. Try ordinary `/voice ask` with “What is my battery percentage?” to verify the tool-enabled path. Try Ctrl+C during a longer tool-free response, and `/voice tts stop` after the prompt returns, to verify cancellation.

### Voice activity detection

Both `/voice ask` and `/voice ask --no-tools` use local WebRTC VAD by default. The detector uses sensitivity mode 2 on 20 ms PCM frames, confirms the start after three consecutive speech-positive frames, and retains pre-roll so those frames and nearby earlier audio reach transcription. It stops after the trailing silence threshold or the hard capture limit. Short speech-like bursts are discarded unless enough voiced audio accumulates. A capture with no sustained speech produces no STT upload. Fixed-duration `/voice test`, `/voice transcribe`, and STT benchmarks keep their existing behavior. [WebRTC VAD frame requirements and Windows wheel](https://pypi.org/project/webrtcvad-wheels/2.0.14.post1/)

### Voice mode

Run `python main.py --voice` or enter `/voice start` in NEON. Once you see **Listening**, say your first question at normal volume. NEON uses VAD to end capture, honors the selected STT language (default `auto`), selects the reply language, and opens a follow-up window after the answer. When you stop speaking for the follow-up window, NEON returns to **Standby**. Say “Hey NEON” or press F8 to ask another question.

Voice mode reuses active microphone and Groq permissions, including grants restored through `/voice trust on`. If either is missing, NEON stays in typed chat and reports what authorization is needed. The configured TTS provider is used when authorized. If online TTS is unavailable or unauthorized, replies are displayed as text. Wake standby uses the existing optional local model. If it is missing, cannot load, or has trouble recognizing your pronunciation, the first question and F8 still use direct microphone capture.

| Key at the voice prompt | Action |
| --- | --- |
| F8 | Listen without a wake phrase. During playback, cancel speech and listen once the output stream has closed. |
| F9 | Toggle **Muted**. Muting stops capture and playback, cancels pending voice steps, and blocks new capture until you unmute. |
| Esc | Cancel the current capture or reply and return to standby. For an in-flight network request, NEON discards the result when the request returns. |

The keys apply while the NEON voice prompt has focus. Tool confirmations still use the typed approval prompt. Use `/voice stop` to return to typed chat. This leaves saved permissions in place, so `/voice start` can reuse them. Use the individual voice commands to manage permissions or troubleshoot devices and wake detection.

### Local Hey NEON wake word

Wake listening starts disabled unless you separately authorize auto-start. It uses openWakeWord on CPU with an exact **Hey NEON** ONNX model. The published model comes from nfarina/neon, whose repository carries an MIT license. Its training notes document the external corpora used for augmentation. Download the model and its two feature extractors separately into the ignored `data/wake` directory. The app loads the local files and makes no model download or API call while waiting for the phrase. Porcupine also supports custom Windows keywords, with a Picovoice account and AccessKey. [Hey NEON training and model provenance](https://github.com/nfarina/neon/blob/a63a945acc045ff12a340c2237606d7c2bc1ed84/wake/README.md) [Source license](https://github.com/nfarina/neon/blob/a63a945acc045ff12a340c2237606d7c2bc1ed84/LICENSE) [openWakeWord Windows runtime and model licensing](https://github.com/dscripka/openWakeWord) [Porcupine Python SDK](https://picovoice.ai/docs/quick-start/porcupine-python/)

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-wake.txt
New-Item -ItemType Directory -Force data/wake | Out-Null
$wakeModelSource = 'https://raw.githubusercontent.com/nfarina/neon/a63a945acc045ff12a340c2237606d7c2bc1ed84/wake/models'
foreach ($wakeModelFile in 'hey_neon.onnx', 'embedding_model.onnx', 'melspectrogram.onnx') {
    Invoke-WebRequest -Uri "$wakeModelSource/$wakeModelFile" -OutFile "data/wake/$wakeModelFile"
}
```

1. Enable the microphone with `/voice on` and authorize transcription with `/voice stt on`. Wake mode requires the 16000 Hz sample rate.
2. Run `/voice wake on` in the interactive terminal. Say “Hey NEON” followed by one question. The prompt announces detection immediately. The detector hands the detection frame and subsequent audio directly to VAD on the same stream. The resulting question follows the normal transcription, conversation, and optional spoken reply flow.
3. Use `/voice wake status` to see the selected microphone, successful stream opens, scored frames, overflows, queue drops and activations. On an armed, idle prompt the microphone should deliver about 12.5 scoring frames per second. Use `/voice wake debug on` for live scores, full-scale microphone RMS and peak, frame counts and the threshold. Use `/voice wake debug off` to stop live output. Reported detection latency measures processing after the scoring frame, rather than speech-end latency.
4. Use `/voice wake off` or Ctrl+C at the wake prompt to end wake listening. `/voice off` and `/voice stt off` also disarm it.

Listening pauses for typed commands, voice turns, and NEON speech playback. It resumes when the prompt is ready and speech has finished, including after STT or conversation provider errors. Wake audio stays in memory, and only a completed, consented question is eligible for cloud transcription. Similar-sounding phrases can trigger the model, and recognition varies by voice and room. [Upstream wake-model evaluation](https://github.com/nfarina/neon/blob/a63a945acc045ff12a340c2237606d7c2bc1ed84/wake/README.md)

Use `/voice wake sensitivity` to show the current score threshold, `/voice wake sensitivity 0.40` to set it for the session, or `/voice wake sensitivity reset` to restore the configured threshold. The default is 0.40 and the allowed range is 0.20–0.95. Lower thresholds increase sensitivity. Set `NEON_WAKE_THRESHOLD` in your own configuration if you want a different startup value.

Run `/voice on` and `/voice wake calibrate` for a 34-second local session. Speak ordinary sentences first, then say “Hey NEON” once when each of the six prompts appears. Calibration prints the peak scores, counts how many attempts crossed your current threshold, and suggests a threshold when the samples separate. Apply it with the printed sensitivity command. Calibration needs microphone access and the three ONNX files. It makes no STT or chat requests and saves no recordings. If the microphone stream fails to open, check Windows microphone access and use `/voice devices` to find an input that supports 16 kHz mono, then configure its index with `NEON_MIC_DEVICE`.

Validate with 20 fresh normal-volume attempts in a quiet room and record hits and speech-end-to-detection times separately. Repeat at different distances and with moderate noise. Count activations during a timed ordinary conversation and during NEON playback. Calibration samples are used for tuning, so use fresh attempts for this check.

### Continuous conversation after wake

Use `/voice continuous on` to enable follow-ups after a Hey NEON turn. After a spoken answer finishes, NEON opens one VAD window for the next question using the same conversation history and STT language. `NEON_VOICE_FOLLOWUP_SECONDS` defaults to 10 seconds and accepts 0.5 to 60 seconds. The window controls how long speech has to begin. Once VAD detects speech, the existing capture limit and trailing-silence rules apply. Silence and noise that VAD rejects produce no upload.

Say “stop listening,” “सुनना बंद करो,” or “sunna band karo” to return to Hey NEON standby. A spoken stop request goes to the authorized transcription provider and ends the turn before chat or TTS. Inactivity, Ctrl+C at the follow-up prompt, a typed command, or a failed turn also ends the chain. `/voice continuous off` turns off the preference and `/voice continuous status` shows the preference and window. Trusted mode remembers this opt-in, while wake auto-start remains a separate choice.

### Interrupt a spoken reply

NEON uses manual interruption because its current Windows capture and playback paths cannot verify an active acoustic echo canceller. Windows AEC depends on capture-endpoint support and a render reference. WebRTC AEC likewise needs synchronized captured audio and a render reference. [Windows Acoustic Echo Cancellation API sample](https://learn.microsoft.com/en-us/samples/microsoft/windows-classic-samples/acousticechocancellation/) [WebRTC Audio Processing API](https://webrtc.googlesource.com/src/+/refs/heads/main/api/audio/audio_processing.h)

1. With your existing microphone, transcription, and TTS permissions, run `/voice barge on` and start a voice turn with `/voice ask` or Hey NEON.
2. While NEON is speaking, enter `/voice barge interrupt`. Wait for the listening notice, then say the new question without a wake phrase. The command cancels synthesis and playback, joins the speech worker, and starts regular VAD capture with pre-roll from the new microphone stream. Audio spoken before that stream opens is unavailable.
3. Run `/voice barge status` to see command-to-worker-cleanup latency against the 300 ms target, timeout count, and process CPU and memory deltas for the last cancellation. These timings exclude typing time and represent software cleanup. Try it with silence after the command to check that VAD discards the clip. Use `/voice barge off` to disarm manual interruption.

Manual mode starts disabled and trusted settings remember the preference. Playback and microphone capture remain sequential. A cleanup timeout leaves the microphone closed. A new question follows normal permissions and tool confirmations, with earlier completed tool work retained in conversation history.

### Remember voice permissions across restarts

Use `/voice trust on` to choose which microphone, Groq STT, Edge TTS, and spoken reply settings to save. Groq requires your own Free-plan confirmation and separate upload approval. NEON does not verify billing automatically or change the configured cloud access gates. The gitignored `data/voice-trust.json` file stores preferences and salted fingerprints, with no API keys. Startup prints a summary of restored permissions. Configuration changes such as a rotated Groq key, a changed microphone, or a disabled cloud gate invalidate the affected approvals.

| Command | Effect |
| --- | --- |
| `/voice trust status` | Show saved grants and preferences. |
| `/voice trust off` | Clear saved grants, disarm wake, and revoke active voice permissions. |
| `/voice trust reset` | Clear saved grants and preferences. Active choices last until the session ends or you revoke them. |
| `/voice wake autostart on` | Separately authorize the microphone to listen for Hey NEON at future startups. Requires saved microphone and Groq grants and the wake model setup above. |
| `/voice wake autostart off` | Disable future wake auto-start. Use `/voice wake off` to stop wake listening in the current session as well. |

Restoring microphone permission alone opens no stream. Individual `/voice off`, `/voice stt off`, `/voice tts off`, and `/voice wake off` commands also clear the corresponding saved grants or auto-start preference. Changing the conversation route clears saved wake auto-start because it changes where an automatically captured question may go. `/voice reply on` and `/voice reply off` update the spoken reply preference while trust is enabled. Tool confirmation requirements still apply to all wake and manual voice turns.

| Setting | Default | Behavior |
| --- | --- | --- |
| `NEON_VAD_ENABLED` | `true` | Enables speech-ended capture for voice conversations. |
| `NEON_VAD_START_TIMEOUT_SECONDS` | `5` | Waits for speech start, configurable from 0.5 to 15 s. |
| `NEON_VAD_TRAILING_MS` | `700` | Silence needed to end speech, configurable from 200 to 2500 ms. |
| `NEON_VAD_PREROLL_MS` | `300` | Audio kept before the potential onset, configurable from 0 to 1000 ms. |
| `NEON_VAD_MIN_SPEECH_MS` | `250` | Minimum classified voiced time, configurable from 60 to 2000 ms. The default rounds up to 260 ms at 20 ms per frame. |
| `NEON_VAD_MAX_SECONDS` | `30` | Absolute capture cap from 1 to 60 s, further limited by `NEON_AUDIO_MAX_RECORD_SECONDS`. |

VAD supports 8, 16, 32 and 48 kHz. Fixed capture remains available for other supported microphone rates. A long pause can end a question, and loud noise or very quiet speech can be misclassified. Increase the trailing threshold if you often pause mid-question. At the hard cap, NEON retains the captured portion of sustained speech, and the estimated endpoint may represent a cutoff.

The performance view reports the speech detection offset, classified voiced time, trailing silence, and stop reason. It estimates speech end from the last positive frame and the input callback timing. **Estimated speech end to playback start** ends at the software output stream's start. It does not measure acoustic speech or speaker onset.

Start NEON in PowerShell with `.\.venv\Scripts\python.exe main.py`. At the NEON prompt, authorize STT and TTS as needed, then try:

```text
/voice on
/voice stt on
/voice tts on
/voice vad status
/voice vad on
/voice ask
/voice perf last
```

Start speaking after the notice. Try a short greeting, a question longer than five seconds, and a question with a pause shorter than 700 ms. Repeat with `/voice ask --no-tools`. Stay silent for one turn and verify that NEON returns without uploading. Press Ctrl+C during capture to check cancellation. Compare with `/voice vad off` followed by `/voice ask`, then run `/voice test` to confirm the microphone diagnostic still records for its configured fixed duration.

### Voice AI timeout and retry policy

In the profiled RAM turn, two failed Gemini attempts took 20.366 s and 20.146 s, about **92% of the 44.078 s AI stage**. The successful request took 0.966 s, the local tool took 0.001 s, and the follow-up took 1.089 s. The two slow attempts align with the existing 20-second Gemini HTTP timeout. That trace did not record the exception subclasses or server statuses, so the exact failure categories for that run are unknown.

| Voice-only setting | Default | Range |
| --- | --- | --- |
| `NEON_VOICE_AI_ATTEMPT_SECONDS` | 10 seconds | 1–30 seconds |
| `NEON_VOICE_AI_BUDGET_SECONDS` | 18 seconds | 1–90 seconds |
| `NEON_VOICE_AI_MAX_RETRIES` | 1 | 0 or 1 |

The voice turn shares one wall-clock budget across model validation, generation, provider fallback, and follow-up calls. Each new network operation receives the smaller of the configured attempt timeout and the remaining budget. Synchronous HTTP uses per-operation transport timeouts, so a blocked call may return after the scheduling deadline. NEON rejects a late result and starts no further model request after expiry. Gemini's SDK is configured for one attempt, and an eligible voice retry waits 150 ms. Rate limits are not retried inline in voice mode, and error bodies and credentials stay out of diagnostics. Direct application launches finish locally once the provider selects the workflow. A protected voice launch returns a typed-confirmation instruction without waiting.

If chat fallback is already enabled and an eligible, configured free-tier route is available, an eligible voice failure can move to that route before spending a retry on the primary route. Existing provider authorization, model restrictions, cooldowns, and fallback order still apply. Continuations after tool execution stay with the original provider and model and never rerun tools as part of a provider retry.

For simple current battery, RAM, CPU, or time requests, the agent can mark its first native tool response as complete once the readings arrive. NEON skips the follow-up only when every requested tool is verified read-only, successfully executed through the normal permission and audit path, and returned complete supported data. Complex requests, missing markers, and incomplete results use the existing continuation. The full structured reading remains in the terminal and shared history. A bounded voice request that fails before the model selects a tool reports the failure without executing a local reading based only on the transcript.

To verify from PowerShell, start `.\.venv\Scripts\python.exe main.py` and authorize recording and STT as above. At the NEON prompt, try:

```text
/auto off
/voice perf reset
/voice ask
/voice perf last
```

Ask “How much RAM is available?” after the recording notice. Inspect the effective timeout, budget, retry count, backoff, transport category or HTTP status, and successful versus failed attempts. Look for “Tool continuation · skipped” when the model emits the marker and all safeguards pass. Repeat with a complex question, such as “How much RAM is available, and explain the difference between available and free memory?” The existing continuation path handles questions requiring interpretation. To test fallback separately, verify an eligible free chat provider is configured and authorized, run `/auto on`, and inspect `/voice perf last` after an eligible failure. Use `/auto off` afterward if that was your prior session preference. Compare fresh live traces before drawing conclusions about latency.

### Recovering completed readings after a model timeout

Voice turns can carry a completion hint in the native battery, RAM, or CPU tool call as well as the existing text marker. NEON removes this hint before validating and executing the tool. A direct answer still requires a complete set of verified read-only results. The performance trace shows the completion signal, reading coverage, and completeness checks when a continuation is needed.

If a continuation fails after a successful read, NEON can display and speak the verified readings from that turn. **Recovered** means the available evidence establishes the readings fully answer the turn. **Partially completed** means some requested work may be missing or the scope could not be established. **Completed** reflects normal success, and turns with no recoverable result still fail. Recovery does not replay tools or turn a safety refusal into an answer. Spoken recovery still requires the existing TTS authorization.

In the Prompt 21.10 live failure trace, Gemini made two client-side read attempts capped at five seconds each. The ten-second Gemini server hint and the 20-second typed attempt limit did not override the voice cap. NEON now gives the first voice attempt up to ten seconds within the same 18-second turn budget. Explicit environment or `.env` settings take precedence. A voice timeout without provider retry guidance leaves the route eligible. Provider-directed waits and quota cooldowns still apply.

## Phase 2 v0.2.0 release acceptance

### Final release results

All **548 automated tests passed**. In the final live session, **12 interactions completed, 2 failed, and 1 was cancelled**. The average estimated time from speech end to playback start was **9.872 seconds**. This metric uses software timestamps for speech boundaries and playback start.

Live testing confirmed unified voice mode, wake-word activation, continuous conversation, multilingual voice switching, system tools, and keyboard cancellation of playback.

### Release limitations

- Automatic speech interruption remains deferred. Use F8 or Esc at the voice prompt to interrupt playback.
- Cloud provider timeouts and wake-word reliability remain areas for improvement.
- Live web search is not yet implemented.

### Reproduce the live checks

Start with the [Windows setup](#windows-setup) in a separate test checkout if you want to preserve session preferences in your usual checkout. Configure only the providers you intend to use. Microphone capture, Groq STT, Edge TTS, persistent trust, wake auto-start, and continuous listening retain separate controls. Optional wake detection requires the Windows ONNX setup under [Local Hey NEON wake word](#local-hey-neon-wake-word).

| Area | Commands and expected results |
| --- | --- |
| Phase 1 typed chat | Start NEON, send a typed question and a contextual follow-up, then run `/status`, `/providers`, and `/tools`. Typed history and routing work, and the microphone stays closed. Decline a confirmation-required action and verify it does not run. |
| Local capture and STT | Run `/voice on` and `/voice test`, then authorize with `/voice stt on` and run `/voice transcribe`. The test stays local and transcription uploads only after consent. Compare `python -m neon.voice.stt.diagnostic --mode fixed` and `--mode vad` for isolated STT phase timings. |
| Replies and language | Authorize `/voice tts on`, enable `/voice reply on`, and set `/voice tts voice auto`. Ask English, Hinglish, Hindi, then English questions, including battery, RAM, CPU, and time. Expect Sonia, Swara, Swara, and Sonia, Roman Hinglish in the terminal, and verified values throughout. Try a specific `/voice tts voice <voice-id>`, then return to `auto`. |
| VAD and streaming | Run `/voice vad on`, then compare `/voice ask` with `/voice ask --no-tools`. VAD ends on trailing silence. The tool-free model stream can begin Edge playback before generation finishes, and each spoken reply uses one voice. A silent clip results in no STT request. |
| Wake and follow-ups | Run `/voice wake on` and `/voice continuous on`. Say “Hey NEON” and a question, then ask a contextual follow-up after playback. Playback finishes before capture opens. Inactivity or “stop listening” returns to wake standby. Check `/voice wake status` and `/voice continuous status`. |
| Interrupt and cancel | Run `/voice barge on`, then `/voice barge interrupt` during playback. Wait for the listening notice and say a new question. Cleanup precedes VAD capture. Check `/voice barge status`. `/voice pipeline stop` cancels a pipeline reply, and `/voice tts stop` cancels speech. Automatic speech-triggered interruption remains deferred. |
| Trust and restart | With an isolated test profile, run `/voice trust on`, then restart and check `/voice trust status`. Grants restore without questions and the microphone stays closed. Separately enable `/voice wake autostart on` to test startup listening. Try `/voice wake autostart off`, `/voice stt off`, `/voice tts off`, and `/voice trust off`, and verify their revocations on restart. |
| Connectivity and recovery | On test infrastructure, exercise a Gemini timeout after a verified read, a failed Groq request, and an Edge failure before or during playback. Verified readings can be recovered without replaying tools. STT performs no upload retry. Edge retains text on failure and uses SAPI only when explicitly configured and safe to start before playback. Existing automated tests simulate these failures without making them a prerequisite for live testing. |
| Privacy and shutdown | Exit with `/exit` while wake is armed or speech is pending. Verify the microphone and output devices are released. Audit logs hold tool names, outcomes, provider metadata, and timings. Raw voice audio, transcripts, and credentials are excluded. |

Use `/voice perf reset`, `/voice perf last`, and `/voice perf summary` to compare fresh runs. Record the **estimated speech end to playback start**, STT network phases, model retries, TTS first PCM, and playback start. Compare cold and warm turns separately. The 2–5 second goal applies under favorable conditions. Historical model-request audits can identify bottlenecks, while an end-to-end measurement requires a live microphone, network, and speaker run. Manual interruption latency, wake false accepts, and bilingual pronunciation still depend on the user’s devices and environment.

## Phase 1 status

The provider-independent chat loop, bounded in-memory history, native tool
calling, local permissions, opt-in fallback, deterministic system readings,
and correlated audit logs are implemented. Gemini, Groq, and NVIDIA on
OpenRouter were live verified before this hardening stage. Use
`python -m pytest` through the virtual environment for mocked failure checks
without consuming quota. Failure-triggered fallback and the optional
OpenRouter alternatives still need live observation on compatible accounts
when naturally available. Application control, local LLM inference, and persistent personal memory remain deferred.


### Mouse, keyboard, and clipboard

NEON executes up to four explicitly requested, ordered steps through the
desktop planner. It interprets English, Hindi, and Hinglish through the same
model request. Desktop input works on an active Windows session. Text and
mouse actions require a supported Notepad editor control. Calculator accepts
a bounded set of arithmetic keystrokes in supported Calculator windows.
An open-and-input plan uses the existing application launch permission policy
and continues only when it can bind input to the verified foreground window.
For active-window requests from voice mode, leave the target window in front.
From the terminal, use a request that includes opening the target, such as
**Open Notepad and type Hello World**.

- **Mouse** uses physical virtual-desktop pixels. Ask for screen dimensions or
  cursor position first if needed. Secondary monitors can have negative
  coordinates. Moves, clicks, scrolling, and drags must stay inside the
  focused editor control. Window chrome, monitor gaps, and other apps are
  excluded. Scroll direction and actual movement depend on the app.
- **Keyboard** supports Unicode text, including Hindi, editing and navigation
  keys, and select all, copy, and paste. Calculator supports digits and basic
  arithmetic. Adjustable settings, dialogs, terminals, browsers, messaging
  apps, and elevated windows are outside the eligible input contexts.
- **Clipboard** supports read, replace, and clear. Clipboard reads display up
  to 4,000 characters in typed chat. Clipboard read results stay out of model
  requests, conversation history, speech, and tool audits. NEON opts its own
  clipboard writes out of Windows clipboard history and cloud upload.
  Application copy shortcuts use Windows and the application's clipboard
  behavior, including any clipboard history or sync the user has configured.

Hold **Esc** during input to stop dispatch. Voice cancellation also applies.
NEON checks the foreground window and focused control between input batches,
skips dependent steps after failure, and attempts to release keys or buttons
that it pressed if input is interrupted. Stopping cannot undo completed
keystrokes or clipboard changes. A dispatch result reports input accepted by
Windows. Confirm text, selection, scrolling, or arithmetic in the app itself.

#### Manual acceptance on Windows

1. Ask **What are my screen dimensions?** and **Where is my cursor?**.
   Compare the physical bounds with the monitor arrangement, then try a point
   in a gap to verify rejection. Use an editor on the secondary display to
   test valid negative coordinates.
2. Ask **Open Notepad and type ?????? ??????**. In the foreground editor,
   try **Sab select karo aur copy kar do**, **Paste it**, and **Press Enter**.
   Verify the contents and selection in Notepad.
3. In a disposable Notepad document, test click, double-click, right-click,
   horizontal or vertical scrolling, and a drag. Dismiss the context menu
   manually before the next request. Hold Esc midway through a drag and
   confirm the left button releases.
4. Ask **Open Calculator and calculate 25 plus 30**. Check
   the display. If the window has not been verified in the foreground,
   retry once it is ready.
5. Set non-sensitive clipboard text, read it in typed chat, and clear it.
   Check that the value appears only in the local display and that the tool
   audit contains just execution metadata.
6. Switch away from Notepad while a planned input is pending. Verify that the
   new window receives no input. With a password field, terminal, or elevated
   Notepad in front, verify that input is rejected.


### Retest desktop integration

- Ask **Can you find Deskbox folder in Neon folder?** with a single matching
  Neon folder under a personal location. If more than one enclosing folder
  matches, give its full local path.
- Ask **From desktop, open Ajay Kote Resume** with a disposable document.
  For duplicate results, reply with the result number, spoken filename with
  extension, or a location such as **the one from Documents**. It is also
  possible to ask where a previous result was found. Results and pending
  clarifications expire and can be cancelled.
- Ask **Can you create a folder on desktop?**, then supply a folder name.
  For an ambiguous new file format, supply the extension when asked.
- Try **Open Notepad and type Ajayi** and **Focus Notepad and type Ajayi**.
  Use a disposable editor tab. Switch away during readiness to check that
  typing stops. Try **Select everything and copy it**, then read the
  clipboard in typed chat to verify local display.
- When Gemini is overloaded or times out, an already enabled and configured
  fallback may handle the initial request. A failure after dispatch does
  not trigger another attempt at the desktop operation.


### Reliable writing in Notepad

For **Type Hello World**, NEON inserts the exact supplied text. For **Write a
short Java program in Notepad**, it composes up to 2,400 characters in the
same plan and inserts them as plain text. **Open Notepad and write** asks what
to write first. The request expires after 60 seconds and can be cancelled.
If you name a running Notepad, NEON can focus its verified window. When
several windows match, choose the intended window before writing.

NEON sends Unicode text directly to the verified writable edit control at
the selection or caret. Typing leaves the clipboard alone. When bounded
local readback is available, NEON checks the resulting document. Otherwise
it reports dispatch with the result unverified. A timeout, changed target,
or readback mismatch stops dependent actions without retrying the insertion.
Opt-in timing diagnostics record only counts and outcomes.

To retest, use a disposable Notepad tab and ask **Open Notepad and write,
I am your personal assistant.** Compare every character, including the
period. Repeat with **In a notepad, write, I am your personal assistant**
from another foreground application. Try repeated punctuation, Hindi,
digits, and multiline Java. Test the missing-content prompt and switch
away from Notepad during a pending operation to check that input stops.

## Local semantic intent routing

NEON can rank capability groups locally with multilingual MiniLM, ONNX
Runtime CPU, Hugging Face Tokenizers, and NumPy. The default
`NEON_INTENT_ROUTING_MODE=observe` records the proposed selection and sends
the existing declarations. `off` skips local classification. `active`
applies a confident selection and uses the full tool set for uncertain,
unsupported, or failed classifications. Routing never grants permission
to run an action. Existing validation, confirmations, tool continuations,
and target checks still apply.

From an activated project environment, explicitly install and benchmark
the optional Windows x64 (AVX2) model:

```powershell
python -m pip install -r requirements-intent.txt
python -m scripts.setup_intent_model
python -m scripts.benchmark_intent_router
```

The setup downloads the pinned model and tokenizer from Hugging Face and
checks both SHA-256 digests. Startup never downloads assets. The runtime
loads locally on the first eligible turn and caches only the exemplar
embeddings in process memory. It uses two CPU inference threads. If
dependencies or assets were missing when the process first tried to load,
restart after setup. `NEON_INTENT_MODEL_DIR` can point to an explicitly
installed copy. Keep observation mode on constrained systems while
checking the model's memory footprint.

The benchmark uses authored calibration and separate held-out examples.
`--calibrate` searches thresholds on calibration rows before reporting
held-out performance. It uses the Gemini SDK with a mock HTTP transport
to measure serialized bytes. It makes no cloud request and reports no
billed token savings.

Run these prompts in typed chat or speak them with `/voice ask` in
observation mode. Use a disposable editor buffer for commands that type
or scroll. The normal execution and confirmation behavior applies.

| Language | Explanation or hypothetical | Direct or compound |
| --- | --- | --- |
| English | Leave the volume as it is. How does speaker balance work? | Tell me the current volume, then lower it one step. |
| Hindi | अगर मैं इस विंडो को छोटा कर दूँ तो ऐप चलता रहेगा? | खुले एडिटर में नमस्ते लिखो और थोड़ा ऊपर स्क्रॉल करो। |
| Roman Hinglish | Window minimize karne se app band hota hai kya? | Edtr me zara skrol upar kr, phir home key daba. |

After a local file search, try **Show the second result**, **दूसरा नतीजा
दिखाओ**, or **Dusra result dikha do**. In PowerShell, join routing and usage
events by turn to check which observed tools the proposal would have omitted.

```powershell
Get-Content logs/provider-requests-diagnostics.jsonl |
  ForEach-Object { $_ | ConvertFrom-Json } |
  Where-Object { $_.event -in 'intent_routing', 'intent_tool_usage' } |
  Group-Object turn_id |
  ForEach-Object {
    $route = $_.Group | Where-Object event -eq intent_routing
    $usage = $_.Group | Where-Object event -eq intent_tool_usage
    [pscustomobject]@{
      Turn = $_.Name
      Decision = $route.reason
      ProposedGroups = $route.groups -join ', '
      ActualGroups = $usage.actual_groups -join ', '
      MissingTools = $usage.tools_missing_from_candidate -join ', '
    }
  } | Format-Table -AutoSize
```

Usage events summarize registered tool results, including denied or failed
results. A turn without observed results has no usage event. Tool usage
measures agreement with the provider and local dispatcher on that turn.
The routing events omit transcripts, arguments, errors, embeddings, and
result values. The scores are ranking signals rather than probabilities.

### Intent router accuracy evaluation

The router blends nearest-exemplar cosine scores with a regularized NumPy
multi-label classifier fitted to the same public MiniLM embeddings. A
balanced linear action-versus-conversation head adds an abstention signal
without another model pass. It
combines bounded recent context and independently supported action groups.
Close, credible action candidates can share a small tool set. Competing
conversation cues, missing context, and weak or scattered evidence retain
all tools. Scores are ranking signals. The model and optional dependencies
are unchanged, and observation remains the default.

The original 99 held-out examples remain unchanged. The 78-example
independent set and 45-example safety holdout are separate from both
training and the 87 calibration examples. The new 34-example evaluation
is frozen and separate from both. The benchmark supports these
offline runs:

```powershell
python -m scripts.benchmark_intent_router
python -m scripts.benchmark_intent_router --independent
python -m scripts.benchmark_intent_router --safety
python -m scripts.benchmark_intent_router --fresh
python -m scripts.benchmark_intent_router --safety --no-action-head
python -m scripts.benchmark_intent_router --safety --legacy
python -m scripts.benchmark_intent_router --calibrate --scorer supervised
```

Use `--scorer exemplar`, `descriptions`, `supervised`, or `hybrid` to
compare the scoring methods. The benchmark reports effective capability
recall, including full-tool fallback, separately from top-group accuracy.
It uses mock SDK serialization only. Before considering active mode, review
observation results on mixed-language speech, how-to and hypothetical
questions, short contextual follow-ups, and sensitive requests.

### System prompt benchmark and manual checks

Run `python -m scripts.benchmark_system_prompt` from the repository root.
The offline benchmark captures synthetic agent requests and measures their
serialized Gemini and chat-completions bodies. Its token estimate divides
UTF-8 system-prompt bytes by four and rounds up. It measures assembly up to
the first provider call, including tool schema construction and excluding
serialization and network time.

In a normal observation-mode session, try these checks with a disposable
Notepad buffer and a playback level you can restore.

1. Ask **Why do leaves change color?** and follow up with **What about
   evergreens?**. Check that the answer uses the prior conversation.
2. Ask **Notepad ki window minimize kar do**, then **पहले जैसा कर दो।**
   Check the window state after each authorized action.
3. Ask **Open Notepad and lower the volume by ten percentage points**.
   Check both outcomes, then ask **Restore the previous volume** if a prior
   output target is available.
4. Ask **Don't close the window. Explain what closing it would do.**
   Check that the window stays open. Repeat with a hypothetical in Hindi
   or Hinglish.
5. With `/voice ask`, ask for your current battery level, then try
   `/voice ask --no-tools` with a general question. Check that the spoken
   reply matches the turn's language and that the tool-free reply makes
   no claim to current system readings.

Observation keeps the applicable instructions for the offered tool set,
even when the router proposes conversation or its model is unavailable.

### Conversation context limits

NEON retains up to `NEON_CONTEXT_MAX_TURNS` completed turns locally (12 by
default). It applies a soft UTF-8 byte budget to the history sent with a
request. `NEON_CONTEXT_HISTORY_BYTES` defaults to 3072 and
`NEON_CONTEXT_RECENT_TURNS` defaults to three verbatim turns. Set the byte
budget to zero to send the full retained transcript, or set the turn limit
to zero to disable transcript retention.

The current request is always sent verbatim. When history exceeds the budget,
NEON keeps recent turns, recognized preferences, and older turns with distinctive
word overlap. It may send only a marked excerpt of an older assistant reply or
omit a lower-priority turn. Up to four short, explicitly phrased preferences
can outlive the rolling transcript within the current session. Clearing
the conversation also clears those preferences.

Recognized dependent requests and active local workflows can exceed the soft
budget. File selections, verified window targets, writing and application
clarifications, and permission decisions stay in local workflow state. Current
tool calls and results travel together in their original order. The existing
tool policies still apply to follow-up actions and confirmation.

`NEON_COMPACT_TOOL_RESULTS=true` shares identical desktop capability reasons
on the wire and uses compact JSON for chat-completions results. Capability
names, status, verification, errors and paths stay available. The original
results remain local, and unknown result formats keep their data. These
operations use no summarization service or additional model.

Run `python -m scripts.benchmark_conversation_context` for an offline
comparison across lengths 1, 5, 10, 20 and 50. It uses synthetic turns and
provider serialization. In a normal observation-mode session, try these
checks with disposable files or windows.

1. Search for a disposable PDF and say **Open the first one**. Check that
   NEON uses the selected local result and reports the observed handoff.
2. Say **Maximize Notepad**, **Do the same for Chrome**, then **Restore that
   window**. Check that only the requested windows change in that order.
3. Start a draft, add an unrelated exchange, then say **Continue the previous
   task**. Check that the reply uses the known draft context or asks which task.
4. Say **Write** to start a writing clarification, then **Cancel that
   operation**. Verify no text was inserted. For a separate action requiring
   terminal confirmation, decline and verify that no action ran.
5. Repeat a file follow-up in Hindi or Roman Hinglish, such as **पहला नतीजा
   खोलो** or **Pehla result kholo**.

### Provider usage and end-to-end performance

`python -m scripts.provider_usage_report` summarizes locally observed
requests, retries, continuations, fallback, latency, and provider-reported
token counters by request, turn, session, and UTC day. It reads the existing
metadata logs. For a local quota estimate, pass your service's limits with
`--provider groq --daily-generation-limit N --daily-token-limit M`.
Rolling minute peaks and remaining capacity reflect this installation's
observations. Other clients and earlier uninstrumented requests are absent.
Unknown sends and missing usage are identified separately.

Cached input and thinking counters can overlap input or output already
reported by the provider. The totals use the provider's total field and
streaming snapshots replace earlier values from the same attempt. Missing
fields stay unavailable. STT recordings and TTS synthesis have separate
timings and are outside the LLM token rollup.

#### Offline performance report

The Prompt 21.9 harness completed 16 synthetic turns and 18 mocked Gemini
generation requests in two passes, with two continuations and zero failures.
The counters were fixtures: 2,160 input, 252 output, 450 cached input,
72 thinking, and 2,484 total. They exercise the accounting path without
measuring provider usage.

| Offline measurement | Median | P95 |
| --- | ---: | ---: |
| Turn after the first case | 31.51 ms | 51.20 ms |
| First HTTP response headers | 4.84 ms | 14.27 ms |
| Simulated first device PCM | 43.02 ms | 51.08 ms |
| Tool schema construction | 13.86 ms | 14.51 ms |
| Context selection | 0.02 ms | 0.88 ms |

The first case took 3.06 seconds, including local intent model initialization.
The warm long-history comparison used the same synthetic prompt, model and
source transcript. The serialized request fell from 53,397 to 43,659 bytes
when the byte budget was applied. Historical actual token savings and live
audio latency were unavailable. The first areas to measure on a live run
are provider wait time and real first-playback latency. The offline trace
also identifies tool schema construction and intent cold start as local costs.

Observation produced two confident proposals that covered the simulated
tools, with no observed tools omitted. Fourteen proposals took the full-tool
fallback, including ten cases suitable for review because the top group
matched the labeled task. Both Hinglish cases ranked the wrong group first
on each pass. The two verified window restores each had a potential
tool-declaration reduction of 26,617 bytes. These are estimates from
simulated tool outcomes and no active routing was used.

#### Reproduce the benchmark and measure real voice turns

```powershell
python -m scripts.benchmark_live_performance --repeats 2 --output logs/performance-21.9-offline.json
```

For real generation, first verify the Groq Free plan or the OpenRouter free
key and model in your existing configuration. Then explicitly approve the
synthetic requests by running one of the following commands for the
verified account. The harness excludes Gemini live generation because the
configured project billing tier cannot be verified by the harness.

```powershell
python -m scripts.benchmark_live_performance --live-provider groq --approve-live-free-tier --request-limit 12 --token-budget 120000 --output logs/performance-21.9-live-groq.json
python -m scripts.benchmark_live_performance --live-provider openrouter --approve-live-free-tier --request-limit 12 --token-budget 120000 --output logs/performance-21.9-live-openrouter.json
```

Each run allows at most 20 generation attempts, reserves room from the
serialized payload and output cap, and stops scheduling work on quota,
rate limits, remaining-budget failure, or unknown usage after a possible
submission. The reservation is a conservative proxy. The provider decides
the final token count. The benchmark uses synthetic documents, simulated
desktop tools and simulated audio even in live generation mode.

For hardware measurements, separately authorize STT, playback and any
local action using the normal interactive controls. Use `/providers` and
`/status` to confirm the route, then `/voice perf reset`. With `/voice ask`,
try **Tell me a short fact about tides**, **अभी बैटरी कितनी है?**, or
**Notepad ki window maximize karo** in a disposable window. Try
**Restore that window** as a follow-up. Use `/voice ask --no-tools` for
streamed conversation. After playback completes, `/voice perf json` exports
metadata-only timings with the turn ID for joining with the usage report.

First device PCM is a software proxy for first audible response. If a
backend only reports playback submission, the export keeps that as a
separate milestone. Recording, VAD, transport, synthesis, and playback
can overlap. Compare stage offsets and the total wall time without adding
overlapping durations. STT time to response headers includes network wait
and server transcription time.

### Voice bottleneck validation

Run the offline benchmark from PowerShell without contacting any provider
or playing through the speaker.

```powershell
.\.venv\Scripts\python.exe -m scripts.benchmark_voice_bottlenecks
```

For manual validation, use only your already-authorized providers. Start
NEON, check `/status`, and run `/voice perf reset`. Use `/voice ask`
for each of these checks.

1. Say **Open Calculator**. The terminal should show the opening status
   and the action should dispatch before audio starts. With speech enabled,
   expect one spoken outcome. Check `/voice perf last` for dispatch and
   playback ordering. Use a disposable app or window for action tests.
2. Say **Open Notepad**, **Minimize Notepad**, and **Restore that Notepad
   window** in consecutive turns. The restore should affect only the
   verified minimized window. Repeat with a different named app in the
   restore request and verify that the original window stays minimized.
3. Say **avaas thori kam karo** and check playback volume. Say
   **avaas thori kam mat karo** and verify that no volume change occurs.
   The direct “slightly lower” request uses the existing ten-point step.
4. On cold and warm turns, compare **Edge time to first audio chunk**,
   **Streaming decoder initialization**, **TTS first decoded PCM**,
   **Speaker stream open**, and **Interaction start to first device PCM**.
   Watch for underruns. These timings distinguish Edge response wait from
   local buffering and speaker startup.
5. If a Gemini request times out, inspect the effective **Gemini attempt
   timeout** and the `http_attempt` metadata. The default voice read
   limit is ten seconds on the first attempt, and a retry gets at most the
   remaining 18-second turn budget. Check for an explicit session or
   `.env` override if the client still uses five seconds.
