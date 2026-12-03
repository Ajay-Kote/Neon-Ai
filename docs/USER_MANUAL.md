# NEON user manual

For NEON v0.3.0 on Windows. NEON is a terminal-based assistant you can type to or speak with in English, Hindi, and Roman Hinglish. It can answer general questions through a configured chat provider and perform supported Windows actions on request.

## Contents

- [Install NEON on Windows](#install-neon-on-windows)
- [Configure your chat provider](#configure-your-chat-provider)
- [Start your first typed session](#start-your-first-typed-session)
- [Set up voice and hotkeys](#set-up-voice-and-hotkeys)
- [CLI command reference](#cli-command-reference)
- [Permissions and approvals](#permissions-and-approvals)
- [All 64 Windows tools](#all-64-windows-tools)
- [Four desktop workflows](#four-desktop-workflows)
- [Troubleshooting](#troubleshooting)
- [Privacy and limits](#privacy-and-limits)

## Install NEON on Windows

Use an interactive Windows desktop session, a local copy of the NEON repository, PowerShell and Python 3.12, the version used in the repository setup instructions. You'll need internet to install dependencies and use cloud chat. Voice input also needs a working microphone with Windows permission for desktop apps. Use a speaker or headphones if you want to hear replies. Standard setup uses your normal Windows account. Windows permissions, application elevation and device support affect individual tools.

Open PowerShell in the repository folder containing `main.py` and run:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path -LiteralPath .env)) {
    Copy-Item -LiteralPath .env.example -Destination .env
}
```

The commands use the virtual environment directly and work without activating it. Copying the template leaves an existing configuration in place. The base requirements include the chat SDK, terminal interface, Windows adapters, and core voice dependencies. Wake-word detection and local intent scoring use separate optional dependencies and model assets. [Repository setup](../README.md#windows-setup) · [Base dependencies](../requirements.txt)

## Configure your chat provider

Open your local `.env` in a text editor. Set `LLM_PROVIDER` to your chosen provider and fill in its key and model fields. The angle-bracket values below are placeholders. The shipped model IDs are configuration defaults/examples, and eligibility depends on your actual account and current provider availability. Process environment variables override values in `.env`. Restart NEON after changing settings.

| Provider | Required fields for that route | Account checks |
|---|---|---|
| Gemini | `LLM_PROVIDER=gemini`, `GEMINI_API_KEY=<your Gemini API key>`, `GEMINI_MODEL=gemini-3.1-flash-lite` or a supported Gemini model | Use a Gemini key for your own project. With the ordinary single-provider configuration, start with the key and model. Your project billing and quota settings apply. |
| Groq | `LLM_PROVIDER=groq`, `GROQ_API_KEY=<your Groq API key>`, `GROQ_MODEL=qwen/qwen3.8-27b` or an eligible configured model, and `GROQ_FREE_TIER_CONFIRMED=true` | Verify the organization is on the Free plan before setting the flag. This is separate from Groq speech-to-text authorization. |
| OpenRouter | `LLM_PROVIDER=openrouter`, `OPENROUTER_API_KEY=<your OpenRouter API key>`, `OPENROUTER_MODEL=nvidia/nemotron-3.5-lightning:free` or an eligible explicit free endpoint | Use a Free-plan workspace and an explicit tool-capable model ending in `:free`. NEON checks route eligibility and enforces its paid-model restriction. |

Start with one working route. For quota-managed multi-provider use, set `LLM_QUOTA_PROFILES` to one line of JSON. Each entry has the exact `model`, a stable nonsecret account or project `scope`, and the `free_tier_verified` and `tool_calling_verified` booleans. Set those booleans after checking the account and model. External Groq and OpenRouter profiles also require account-specific `rpm`, `tpm` and `rpd` values. Set Groq's `daily_reset` to the verified account reset policy. Gemini profiles for the same project share a scope. The configured provider's route must be eligible before it can answer. [Provider configuration](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L116) · [Configuration reference](DOCUMENTATION_AUDIT.md#configuration-inventory)

Useful options include `NEON_RESPONSE_STYLE=concise` or `detailed`, `NEON_CONFIRM_ALL_APP_LAUNCHES=true` to require typed launch approval, and `NEON_SCREENSHOT_DIRECTORY` to choose a local destination. Leave `LLM_ALLOW_PAID_MODELS=false`; the application rejects enabling paid-model routing. Keep provider keys in your local configuration. [Settings source](../neon/core/config.py) · [Template](../.env.example)

## Start your first typed session

```powershell
.\.venv\Scripts\python.exe main.py
```

At the prompt, enter `/status` to see the provider, model and fallback state. If the provider appears unavailable, use `/providers` and resolve the reported problem before relying on a reply. Try a general question such as “Why do leaves change color?” and then a local reading such as “How much RAM is in use?” Use `/tools` to inspect the available registrations and declared permissions. Type `/clear` to clear the active conversation and contextual state, or `/exit` to leave. Natural-language examples throughout this manual are suggested prompts. Their interpretation depends on the active provider, context and device capabilities. [Typed dispatch](../main.py#L302)

### Switch providers and control fallback

Use `/switch gemini`, `/switch groq`, or `/switch openrouter` after configuring the route. `/model` shows which provider and model are active. Use `/providers` to inspect readiness, cooldowns and locally estimated capacity where available. If you want to keep recent conversation out of the next provider request, use `/clear` before switching.

Automatic cross-provider fallback starts off. Use `/auto on` or `/auto off` to change it for the session. Set `LLM_FALLBACK_ENABLED=true` only if you want fallback at startup. Eligible routes follow `LLM_FALLBACK_ORDER`. The copied template sets Gemini, OpenRouter, Groq; the code default when the setting is absent is Gemini, Groq, OpenRouter. An eligible primary can recover after cooldown. Configured OpenRouter alternate models have separate opt-in settings. Switching or fallback can send recent conversation to another configured service. Local quota estimates reflect NEON's observations, while account capacity can also be used by other clients. [Provider routing](../neon/llm/router.py) · [Fallback configuration](../.env.example#L11)

## Set up voice and hotkeys

### Start with one voice question

1. Put your Groq key in `GROQ_API_KEY` and set `NEON_STT_CLOUD_ENABLED=true` in `.env`. Restart NEON. The chat provider can remain Gemini or OpenRouter.
2. Enter `/voice devices` to see inputs and `/voice on` to enable recording. If the default microphone is wrong, set `NEON_MIC_DEVICE` to a displayed input index, restart and enable voice again. Use `/voice test` for a local input check.
3. Enter `/voice stt on` and read the terminal consent prompts. Groq receives the authorized recording for transcription. `/voice stt status` shows current authorization.
4. Try `/voice transcribe` to display a transcript before sending a voice question to chat. Then use `/voice ask` to record and answer one question. `/voice ask --no-tools` requests a tool-free streamed answer where supported.
5. If you want audio replies, configure TTS as described below. The terminal can display replies without synthesis.

Use `/voice stt language auto`, `en`, `hi`, or `hinglish` with the same command prefix. Auto delegates recognition-language selection to the transcription provider. Use `hi` for Hindi and `hinglish` for mixed Hindi-English in Roman script. A local normalizer can transliterate Devanagari in Hinglish transcripts. Test your own pronunciation and device, especially before asking for an action. [Voice setup and STT](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L869) · [Voice command implementation](../neon/voice/cli.py#L258)

### Enable spoken output

For local Windows speech, enter `/voice tts provider sapi`, then `/voice tts on`. The available voices depend on the Windows voices installed on your system. For online speech, set `NEON_TTS_CLOUD_ENABLED=true`, restart, select `/voice tts provider edge` and approve the online flow with `/voice tts on`. Edge receives the text selected for synthesis. Use `/voice tts voices` to find a voice, `/voice tts test` to check playback, and `/voice reply on` to allow spoken answers. `NEON_TTS_OFFLINE_FALLBACK_ENABLED=true` permits eligible local SAPI fallback. Language selection and voice availability vary by provider. [Speech commands](../neon/voice/tts/cli.py) · [Speech providers](../neon/voice/tts/service.py)

### Continuous voice mode and standby

Enter `/voice start` after setting up recording and transcription. The session can listen, transcribe, answer, and open a brief follow-up window before returning to standby. Use `/voice stop` to return to typed chat. The startup command `.\.venv\Scripts\python.exe main.py --voice` requests voice immediately, so use it after establishing the required configuration and consent. Use `/voice trust status` to review saved trust, `/voice trust on` to opt into the application prompts, and `/voice trust reset` to clear saved choices. Consent and permissions can be revoked with the relevant voice commands.

| Control | In the active voice prompt |
|---|---|
| **F8** | Start listening or interrupt active playback to request a new turn. Respects microphone mute. |
| **F9** | Toggle microphone mute. Muting cancels active listening and stops current speech. |
| **Esc** | Cancel the active voice interaction, stop speech and clear pending application clarification. Completed desktop actions remain in effect. |

Optional **Hey NEON** wake requires 16 kHz audio, `requirements-wake.txt`, and three ONNX files in `data/wake`: `hey_neon.onnx`, `melspectrogram.onnx`, and `embedding_model.onnx`. Install the dependency file with `.\.venv\Scripts\python.exe -m pip install -r requirements-wake.txt` and follow the repository's pinned asset download instructions. Use `/voice wake on` after enabling recording and transcription, and `/voice wake status` to diagnose readiness. If the files are missing, F8 remains the direct option in voice mode where capture is available. The wake phrase activates listening; it does not identify a speaker. [Pinned wake setup](../README.md#local-hey-neon-wake-word) · [Hotkey implementation](../neon/voice/cli.py#L506)

Optional local intent scoring is separate from wake and transcription. To use the documented Windows x64 AVX2 model, install `requirements-intent.txt` in the environment and run `.\.venv\Scripts\python.exe -m scripts.setup_intent_model` to download and verify the pinned assets. Default `observe` mode scores proposals without pruning offered tools. Leave experimental `active` mode off for initial use. [Intent setup](https://github.com/Ajay-Kote/Neon-Ai/blob/6eee766728e63a017585e16746a5bd1a6d8ea053/README.md#L1481)

## CLI command reference

Grouped alternatives below are choices. For example, type `/voice perf status` or `/voice tts volume 70`. Square brackets indicate optional arguments. Commands prefixed with `/` are entered in NEON. Use your virtual environment's Python for startup forms. Invalid commands show usage guidance or an error in the terminal. Transcription and voice benchmarks require suitable configuration and cloud authorization.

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

## Permissions and approvals

| Access | What happens |
|---|---|
| Read-only | NEON can make an eligible query. Some reads still require an explicit request or valid selection. Clipboard text is a special typed-only local read. |
| Low-risk | NEON can perform an eligible action after runtime checks, such as adjusting playback volume or focusing a uniquely identified window. A registered low-risk label can still lead to approval or denial when the specific action or target requires it. |
| Confirmation required | Review the exact target in the terminal. Type `y` to approve or `n` to decline. Some prompts expire. A spoken request for a protected action asks you to make the request through the typed path. |
| Blocked | NEON denies unsupported or unauthorized actions, including unresolved protected targets. Clarify the request or use a supported action. |

Use disposable files and editor buffers when learning. Save your work before closing an app, locking Windows or requesting a power action. Re-read the preview for replacement, moves, renames and recycle operations. When a workflow reports partial completion, check which steps already ran before asking again. [Permission policy](../neon/security/permissions.py) · [Typed confirmation](../main.py#L115) · [Tool execution](../neon/tools/execution.py)

## All 64 Windows tools

The IDs are the identifiers shown by `/tools`. Use the natural-language prompts as examples. When a prompt refers to a selected file, app, window or display, establish that selection first. Capturing screens, changing input and modifying files warrant a disposable fixture even when the action can run directly. Use [the testing checklist](MANUAL_TEST_CASES.md) for controlled validation.

### System readings

| Tool and purpose | Permission in practice | English | Hindi | Roman Hinglish |
| --- | --- | --- | --- | --- |
| `get_local_time` · Get the current date and time from the host Windows clock. | Read-only. | What time is it? | अभी स्थानीय समय क्या है? | Abhi local time kya hai? |
| `get_battery_status` · Read the host battery percentage, active charging, and AC connection status. Null readings indicate unavailable information. | Read-only. | How much battery is left? | बैटरी कितनी बची है? | Battery kitni bachi hai? |
| `get_memory_usage` · Read total, used, and available physical RAM in bytes and RAM usage percentage. | Read-only. | How much RAM is in use? | कितनी रैम इस्तेमाल हो रही है? | Kitni RAM use ho rahi hai? |
| `get_cpu_usage` · Read system-wide CPU utilization, logical and physical core counts, and processor architecture. | Read-only. | Show current CPU utilization. | अभी सीपीयू का उपयोग दिखाओ। | Abhi CPU load dikhao. |
| `get_disk_usage` · Read total, used, and free bytes by local Windows drive letter. | Read-only. | How much space is free on C drive? | सी ड्राइव में कितनी जगह खाली है? | C drive mein kitni free space hai? |
| `get_system_uptime` · Read elapsed seconds since the local operating system booted. | Read-only. | How long has Windows been running? | विंडोज़ कितनी देर से चल रहा है? | Windows kitni der se chal raha hai? |
| `list_process_usage` · Rank sampled running processes by resident memory or recent CPU usage. Results may be partial. | Read-only. | Show processes using the most RAM. | सबसे ज़्यादा रैम इस्तेमाल करने वाली प्रक्रियाएँ दिखाओ। | RAM sabse zyada use karne wale processes dikhao. |
| `get_network_status` · Read local interface link status, reported speed, and cumulative traffic. Internet reachability is not tested. | Read-only. | Show my local network adapters. | स्थानीय नेटवर्क अडैप्टर की स्थिति दिखाओ। | Local network adapters ka status dikhao. |
| `get_hardware_temperatures` · Read the highest available CPU or GPU sensor temperature in Celsius. Unsupported sensors are reported. | Read-only. | What CPU temperature can Windows read? | उपलब्ध सीपीयू तापमान दिखाओ। | CPU ka available temperature dikhao. |

### Power and diagnostics

| Tool and purpose | Permission in practice | English | Hindi | Roman Hinglish |
| --- | --- | --- | --- | --- |
| `lock_workstation` · Request locking the current Windows workstation. | Direct when the request and target qualify. | Lock this workstation. | वर्कस्टेशन लॉक करो। | Workstation lock karo. |
| `request_power_action` · Request sleep, hibernate, shutdown, restart or sign-out with typed confirmation. | Typed approval. | Ask me before restarting Windows. | विंडोज़ रीस्टार्ट करने से पहले अनुमति लो। | Windows restart karne se pehle approval lo. |
| `list_power_plans` · List the available Windows power plans. | Read-only. | List my Windows power plans. | विंडोज़ के पावर प्लान दिखाओ। | Windows power plans dikhao. |
| `get_active_power_plan` · Read the active Windows power plan. | Read-only. | Which power plan is active? | कौन सा पावर प्लान सक्रिय है? | Kaunsa power plan active hai? |
| `set_power_plan` · Set and verify an available Windows power plan after typed confirmation. | Typed approval. | Select the Balanced power plan if available. | उपलब्ध हो तो बैलेंस्ड पावर प्लान चुनो। | Balanced power plan available ho to select karo. |
| `run_terminal_diagnostic` · Run the fixed read-only Windows version diagnostic. | Read-only. | Show the Windows version diagnostic. | विंडोज़ संस्करण की जाँच दिखाओ। | Windows version diagnostic dikhao. |

### Installed apps

| Tool and purpose | Permission in practice | English | Hindi | Roman Hinglish |
| --- | --- | --- | --- | --- |
| `list_installed_apps` · List a small sample of installed Windows apps only when the user asks for a list. | Read-only. | List up to five installed apps. | कुछ इंस्टॉल किए हुए ऐप दिखाओ। | Kuch installed apps dikhao. |
| `find_application` · Find a Windows app by name before launching it. Ask the user to choose if ambiguous. | Read-only. | Find Notepad. | नोटपैड ढूँढो। | Notepad dhoondo. |
| `launch_application` · Open one Windows app by discovery ID on an explicit user request. Some apps require typed confirmation. | Typed unless the selected app qualifies for the low-risk exception. | Open the Notepad result I selected. | चुना हुआ नोटपैड ऐप खोलो। | Jo Notepad result select kiya hai use kholo. |

### Running apps and windows

| Tool and purpose | Permission in practice | English | Hindi | Roman Hinglish |
| --- | --- | --- | --- | --- |
| `list_running_apps` · List running user-facing apps and their visible window counts. | Read-only. | Which apps are running? | कौन से ऐप चल रहे हैं? | Kaun se apps chal rahe hain? |
| `list_open_windows` · List window IDs and states, optionally by exact app name or catalog ID. | Read-only. | List the open Notepad windows. | नोटपैड की खुली विंडो दिखाओ। | Notepad ki open windows dikhao. |
| `get_active_window` · Read the current foreground app window. | Read-only. | Which window is in front? | सबसे आगे कौन सी विंडो है? | Abhi foreground mein kaunsi window hai? |
| `focus_window` · Focus the explicitly requested window. | Direct when the request and target qualify. | Focus the selected Notepad window. | चुनी हुई नोटपैड विंडो को सामने लाओ। | Selected Notepad window focus karo. |
| `minimize_window` · Minimize the explicitly requested window. | Direct when the request and target qualify. | Minimize the selected Notepad window. | चुनी हुई नोटपैड विंडो छोटी करो। | Selected Notepad window minimize karo. |
| `maximize_window` · Maximize the explicitly requested window. | Direct when the request and target qualify. | Maximize the selected Notepad window. | चुनी हुई नोटपैड विंडो बड़ी करो। | Selected Notepad window maximize karo. |
| `restore_window` · Restore the explicitly requested window. | Direct when the request and target qualify. | Restore the selected Notepad window. | चुनी हुई नोटपैड विंडो को सामान्य आकार में लाओ। | Selected Notepad window normal size mein lao. |
| `close_window` · Close the explicitly requested window. | Typed approval. | Close the selected disposable Notepad window. | चुनी हुई परीक्षण नोटपैड विंडो बंद करो। | Selected test Notepad window band karo. |
| `show_desktop` · Show the desktop by minimizing discoverable application windows. | Direct when the request and target qualify. | Show the desktop. | डेस्कटॉप दिखाओ। | Desktop dikhao. |

### Playback volume and mute

| Tool and purpose | Permission in practice | English | Hindi | Roman Hinglish |
| --- | --- | --- | --- | --- |
| `get_volume` · Read default playback volume percent. | Read-only. | What is the playback volume? | प्लेबैक की आवाज़ कितनी है? | Playback volume kitna hai? |
| `set_volume` · Set explicitly requested playback volume percent. | Direct when the request and target qualify. | Set playback volume to 30 percent. | प्लेबैक की आवाज़ 30 प्रतिशत करो। | Playback volume 30 percent karo. |
| `adjust_volume` · Adjust default playback volume by percentage points. | Direct when the request and target qualify. | Lower playback volume by five points. | आवाज़ पाँच अंक कम करो। | Volume paanch points kam karo. |
| `get_mute_status` · Read default playback mute status. | Read-only. | Is playback muted? | क्या प्लेबैक म्यूट है? | Playback mute hai kya? |
| `mute_audio` · Mute the default playback device. | Direct when the request and target qualify. | Mute the playback device. | प्लेबैक म्यूट करो। | Playback mute karo. |
| `unmute_audio` · Unmute the default playback device. | Direct when the request and target qualify. | Unmute the playback device. | प्लेबैक का म्यूट हटाओ। | Playback unmute karo. |

### Screen brightness

| Tool and purpose | Permission in practice | English | Hindi | Roman Hinglish |
| --- | --- | --- | --- | --- |
| `get_brightness` · Read supported Windows display brightness percentages. | Read-only. | What brightness levels can you read? | समर्थित स्क्रीन की चमक दिखाओ। | Supported displays ki brightness dikhao. |
| `set_brightness` · Set brightness on one selected display. | Direct when the request and target qualify. | Set the selected display to 40 percent brightness. | चुनी हुई स्क्रीन की चमक 40 प्रतिशत करो। | Selected display ki brightness 40 percent karo. |
| `adjust_brightness` · Adjust brightness on one display by percentage points. | Direct when the request and target qualify. | Lower the selected display brightness by five points. | चुनी हुई स्क्रीन की चमक पाँच अंक कम करो। | Selected display ki brightness paanch points kam karo. |

### Find and open files and folders

Start in a named local folder such as Documents or Downloads. If several matches appear, use the result number from the latest search. NEON can open supported local documents and media through their Windows file association. Search limits and permissions can make a result list partial.

| Tool and purpose | Permission in practice | English | Hindi | Roman Hinglish |
| --- | --- | --- | --- | --- |
| `search_files` · Search file names and metadata in bounded local folders. | Read-only. | Find report.pdf in Documents. | Documents में report.pdf ढूँढो। | Documents mein report.pdf dhoondo. |
| `search_folders` · Search folder names in bounded local folders. | Read-only. | Find a folder named Samples in Documents. | Documents में Samples फ़ोल्डर ढूँढो। | Documents mein Samples folder dhoondo. |
| `list_directory` · List one known or user-named local directory, or select a recent folder result. | Read-only. | List the contents of Documents. | Documents फ़ोल्डर की सामग्री दिखाओ। | Documents folder ki list dikhao. |
| `get_file_info` · Read metadata for a result selected by the user from a recent local search. | Read-only. | Show details for the first search result. | पहले परिणाम की फ़ाइल जानकारी दिखाओ। | Pehle result ki file details dikhao. |
| `get_recent_files` · Find recently modified local files, newest first. | Read-only. | Show recently modified files in Documents. | Documents में हाल ही में बदली फ़ाइलें दिखाओ। | Documents mein recently modified files dikhao. |
| `open_file` · Ask Windows to open a safe document or media file selected from local results. | Direct when the request and target qualify. | Open the PDF I selected from the results. | चुनी हुई पीडीएफ़ खोलो। | Selected PDF kholo. |
| `open_folder` · Ask Explorer to show a named local directory or selected folder result. | Direct when the request and target qualify. | Open Documents in Explorer. | Documents को एक्सप्लोरर में खोलो। | Documents ko Explorer mein kholo. |

### Manage files and folders

For copy and move, name the destination as well as the source. Use the complete new name, including the extension where applicable, for a rename. A request to create a file creates an empty file. Protected file operations can stop after some items have already changed, so inspect the fixture before trying again.

| Tool and purpose | Permission in practice | English | Hindi | Roman Hinglish |
| --- | --- | --- | --- | --- |
| `create_file` · Create one empty file in an explicitly requested directory. | Direct when the request and target qualify. | Create an empty sample.txt in Documents. | Documents में खाली sample.txt बनाओ। | Documents mein khaali sample.txt banao. |
| `create_folder` · Create one folder in an explicitly requested directory. | Direct when the request and target qualify. | Create a folder called Samples in Documents. | Documents में Samples फ़ोल्डर बनाओ। | Documents mein Samples folder banao. |
| `copy_item` · Copy selected files or folders. Replacing one existing file requires typed confirmation. | Direct for eligible copies; typed approval for replacement. | Copy the selected test file to Documents. | चुनी हुई परीक्षण फ़ाइल को Documents में कॉपी करो। | Selected test file Documents mein copy karo. |
| `move_item` · Move selected files or folders on the same volume after typed confirmation. | Typed approval. | Move the selected disposable file to Documents. | चुनी हुई परीक्षण फ़ाइल को Documents में ले जाओ। | Selected test file Documents mein move karo. |
| `rename_item` · Rename one selected file or folder after typed confirmation. | Typed approval. | Rename the selected file to sample.txt. | चुनी हुई फ़ाइल का नाम sample.txt रखो। | Selected file ka naam sample.txt karo. |
| `delete_item` · Send selected files or folders to the Windows Recycle Bin after typed confirmation. | Typed approval. | Send the selected disposable file to the Recycle Bin. | चुनी हुई परीक्षण फ़ाइल रीसायकल बिन में भेजो। | Selected test file Recycle Bin mein bhejo. |

### Pointer and monitor bounds

Pointer coordinates are physical screen pixels. Secondary monitors can have negative coordinate offsets. Check the monitor bounds and bring a disposable Notepad editor to the foreground before requesting pointer input.

| Tool and purpose | Permission in practice | English | Hindi | Roman Hinglish |
| --- | --- | --- | --- | --- |
| `get_cursor_position` · Read the cursor position in physical pixels. | Direct when the request and target qualify. | Where is the mouse pointer? | माउस पॉइंटर कहाँ है? | Mouse pointer kahan hai? |
| `get_screen_dimensions` · Read connected monitor bounds, including negative coordinates. | Direct when the request and target qualify. | Show the monitor bounds. | मॉनिटर की सीमाएँ दिखाओ। | Monitors ke bounds dikhao. |
| `move_cursor` · Move the cursor to explicit coordinates in the active Notepad editor. | Direct when the request and target qualify. | Move the pointer to (300, 250) in Notepad. | नोटपैड में पॉइंटर (300, 250) पर ले जाओ। | Notepad mein pointer (300, 250) par le jao. |
| `click_mouse` · Left-click, right-click or double-click at the cursor or explicit coordinates in Notepad. | Direct when the request and target qualify. | Click at (300, 250) in Notepad. | नोटपैड में (300, 250) पर क्लिक करो। | Notepad mein (300, 250) par click karo. |
| `scroll_mouse` · Scroll vertically or horizontally over the active Notepad editor. | Direct when the request and target qualify. | Scroll down in the active Notepad editor. | नोटपैड में नीचे स्क्रॉल करो। | Notepad mein neeche scroll karo. |
| `drag_mouse` · Drag between explicit points within the active Notepad editor. | Direct when the request and target qualify. | Drag from (300, 250) to (350, 250) inside Notepad. | नोटपैड में (300, 250) से (350, 250) तक खींचो। | Notepad mein (300, 250) se (350, 250) tak drag karo. |

### Keyboard and Calculator

Use a disposable Notepad buffer for typing and editing. Keyboard shortcuts are limited to the supported editing actions, such as select all, copy and paste. Use the Calculator tool for supported arithmetic rather than asking for arbitrary key sequences.

| Tool and purpose | Permission in practice | English | Hindi | Roman Hinglish |
| --- | --- | --- | --- | --- |
| `type_text` · Insert literal or explicitly requested generated Unicode text into the verified Notepad editor. | Direct when the request and target qualify. | Type 'sample text' in Notepad. | नोटपैड में 'sample text' टाइप करो। | Notepad mein 'sample text' type karo. |
| `enter_calculation` · Enter the requested arithmetic into Calculator with digits, decimal points and + - * /. Include final = only when calculation of the result is requested. | Direct when the request and target qualify. | Calculate 2+3 in Calculator. | कैलकुलेटर में 2+3 का परिणाम निकालो। | Calculator mein 2+3 calculate karo. |
| `press_key` · Press a supported editing key or Calculator digit/operator. | Direct when the request and target qualify. | Press Enter in Notepad. | नोटपैड में एंटर दबाओ। | Notepad mein Enter dabao. |
| `keyboard_shortcut` · Use the Notepad shortcut for select all, copy, or paste. | Direct when the request and target qualify. | Select all in Notepad. | नोटपैड में सब चुनो। | Notepad mein sab select karo. |

### Clipboard

| Tool and purpose | Permission in practice | English | Hindi | Roman Hinglish |
| --- | --- | --- | --- | --- |
| `read_clipboard` · Show clipboard text locally for a direct typed request. | Direct typed request only. Local display. | Show my clipboard text here. | क्लिपबोर्ड का टेक्स्ट यहीं दिखाओ। | Clipboard ka text yahin dikhao. |
| `set_clipboard` · Replace clipboard contents with the user's literal text. | Direct when the request and target qualify. | Set the clipboard to 'sample text'. | क्लिपबोर्ड में 'sample text' रखो। | Clipboard mein 'sample text' rakho. |
| `clear_clipboard` · Empty the Windows clipboard. | Direct when the request and target qualify. | Clear my clipboard. | क्लिपबोर्ड खाली करो। | Clipboard clear karo. |

### Screenshots and desktop compatibility

| Tool and purpose | Permission in practice | English | Hindi | Roman Hinglish |
| --- | --- | --- | --- | --- |
| `capture_screenshot` · Save a local screenshot of the primary screen, all monitors, a numbered monitor, the foreground window, or a physical-pixel region. | Direct when the request and target qualify. | Save a local screenshot of my primary screen. | मुख्य स्क्रीन का स्क्रीनशॉट स्थानीय रूप से सेव करो। | Primary screen ka local screenshot save karo. |
| `get_desktop_capabilities` · Detect which desktop capabilities NEON can use on this host. Report current Windows compatibility, input desktop access, prerequisites, and implemented or planned features. | Read-only. | What desktop controls are available on this computer? | इस कंप्यूटर पर कौन से डेस्कटॉप नियंत्रण उपलब्ध हैं? | Is computer par kaun se desktop controls available hain? |

## Four desktop workflows

Workflows can resolve targets and invoke multiple tools. Each tool retains its permission rules. These workflow names describe behaviors rather than slash commands.

| Workflow | What to expect | English / Hindi / Roman Hinglish example |
|---|---|---|
| `open_application` | Looks up an app and opens the authorized match. If multiple apps match, choose the intended entry. The selected app can require typed approval. | Open Notepad. / नोटपैड खोलो। / Notepad kholo. |
| `manage_window` | Resolves an eligible window and applies a supported action. If multiple windows match, clarify the target. Closing can require typed approval. | Minimize the Notepad window. / नोटपैड की विंडो छोटी करो। / Notepad ki window minimize karo. |
| `desktop_plan` | Coordinates up to four supported actions. It may clarify targets, skip dependent actions or stop after a failed step. It can leave earlier completed steps in effect. | Mute playback, then minimize Notepad. / प्लेबैक म्यूट करो, फिर नोटपैड की विंडो छोटी करो। / Playback mute karo, phir Notepad ki window minimize karo. |
| `restore_previous` | Uses verified recent context for supported volume, brightness or window restoration. Clarify when no single recent target applies. | Put the volume back where it was. / आवाज़ पहले जैसी कर दो। / Volume pehle jaisa kar do. |

[Workflow implementation](../neon/core/agent.py) · [Workflow inventory](../tests/tool_inventory.json)

## Troubleshooting

| Symptom | What to check |
|---|---|
| `py` or the environment executable is missing | Confirm Python 3.12 and the Windows launcher are present. Run the environment creation command from the project root and check its output before installing requirements. |
| Module import or package installation fails | Use the same `.venv\Scripts\python.exe` for pip and startup. Check the Python version, package error and network access. Optional model packages have separate manifests. |
| No chat reply, invalid model or quota warning | Review `/providers`, `/model` and `/status`. Verify local key configuration, model ID, provider eligibility and account limits. If a retry interval is shown, wait or select another configured route you authorize. |
| Microphone absent or silent | Use Windows Sound and microphone privacy settings, then `/voice devices` and `/voice test`. Set `NEON_MIC_DEVICE` and restart if the default is wrong. In voice mode press F9 if muted. |
| Transcription denied or inaccurate | Check `/voice stt status`, Groq setup and consent. Test `/voice transcribe` with a non-sensitive phrase and try the explicit language setting. |
| Speech reply missing | Check `/voice tts status` and `/voice reply on`. For Edge verify internet and consent. For SAPI check installed voices and playback device. Try `/voice tts test`. |
| Wake does not trigger | Check 16 kHz, the three wake assets and `/voice wake status`. Use F8 to continue when continuous voice mode is active. |
| Wrong or ambiguous desktop target | Ask for a list or search again and identify the exact app, window, file or display. Stale selections and elevated windows can be rejected. |
| Tool says unsupported or result unverified | Ask which desktop controls are available. Verify the effect in Windows before retrying. Battery, thermal and brightness readings depend on hardware, and dispatched input may have no verified application effect. |
| Protected action requested by voice | Repeat the action in the typed terminal, review its target and explicitly approve or decline. |

## Privacy and limits

- **Chat and fallback.** Your prompt, selected conversation history and eligible tool information may be sent to the active chat provider. Configured fallback can change that recipient. Clear the conversation before switching if you want to avoid carrying recent history into the new route.
- **Audio and speech.** Recording and optional wake detection run locally. Authorized transcription sends recorded audio to Groq. Edge synthesis sends text online, while Windows SAPI can synthesize locally. Review saved voice trust on shared Windows accounts.
- **Local artifacts.** NEON can retain provider and tool metadata in local JSONL logs, quota accounting in SQLite, saved voice trust and screenshot files. Review your screenshot destination and visible content before capturing. Direct typed clipboard reads are displayed locally. Avoid sending keys, transcripts, private file names or screenshots as troubleshooting evidence. Clearing conversation does not erase all local artifacts.
- **Desktop boundaries.** NEON supports registered Windows tools and bounded workflows. File searches can be partial and filesystem writes are scope-limited. Input is restricted to supported actions and targets, principally Notepad and Calculator. The terminal diagnostic is fixed. Screenshots produce local images. The release does not provide general screen understanding, a browser agent, communication connectors, long-term personal memory, autonomous coding agents, scheduling, or an Android companion.
- **Validation.** Hardware, voice accuracy, account eligibility and target behavior vary by environment. The inventory is source-verified. The maintainer reports 1,334 automated passes and 15/15 critical smoke checks. Comprehensive real-Windows validation is incomplete. Use the separate checklist for practical testing.

[Privacy and local retention](../README.md#local-runtime-files-and-retention) · [Audit and validation](DOCUMENTATION_AUDIT.md) · [Development roadmap](DEVELOPMENT_ROADMAP.md)
