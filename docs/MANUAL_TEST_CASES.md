# NEON practical testing checklist

This is a **reconstructed testing resource** for v0.3.0. The original approximately 162-prompt checklist was unavailable in the repository documentation inspected. The IDs below are new. All cases start **pending**. The maintainer-reported baseline of 1,334 automated passes and 15/15 critical smoke checks provides release context and does not establish results for these cases.

[User manual](USER_MANUAL.md) · [Inventory snapshot](../tests/tool_inventory.json) · [Existing validation evidence](DOCUMENTATION_AUDIT.md#testing-coverage-and-manual-evidence)

## Prepare a controlled session

- Record the NEON revision, Windows and Python versions, monitor count, audio devices, interaction mode, language, configured provider alias and applicable test-fixture details. Use a disposable Windows profile or VM, test Notepad buffers, synthetic clipboard text and a small fixture folder in Documents. Substitute your fixture paths and targets in the prompts.
- Prefer mocked, simulated or explicitly controlled tests for power actions, deletion, replacement, window closing, pointer gestures, and credential or provider failures. Never use personal data or a real secret as a credential-filter test. For screenshots, expose only sanitized fixture content. Reset playback, displays and test files after each relevant case.
- In a controlled negative case, verify the final Windows state or mock call count yourself. Visible success text alone does not establish an effect. For actions that can be repeated, inspect the previous result before retrying.
- Provider-dependent cases require a separate approved live session or an appropriate mock. This checklist has no recorded execution from the documentation task.
- Record **pending / pass / fail / blocked / not applicable** with evidence. Use an entry such as `case ID · revision · mode/language · outcome · observed state · redacted evidence · date`. Keep case IDs stable. If the original checklist becomes available, retain its identifiers, exact prompts and recorded outcomes separately and link overlapping cases.

## Tool exercises

Each case targets one registered tool. First satisfy the prerequisite for its stated target, such as making a unique selection from a test search. For protected actions, start with decline and verify the target remains unchanged. Check the success path in a controlled fixture or mock. Natural-language prompts are test inputs. Verify both tool selection and the reported result where your test harness exposes them.

| ID and tool | Proposed English prompt | Expected evidence |
| --- | --- | --- |
| T-01 · `get_local_time` | What time is it? | Time agrees with the Windows clock. |
| T-02 · `get_battery_status` | How much battery is left? | Battery, charging and AC flags match available host information or are reported unavailable. |
| T-03 · `get_memory_usage` | How much RAM is in use? | Physical memory figures agree approximately with Windows readings. |
| T-04 · `get_cpu_usage` | Show current CPU utilization. | CPU load and core information are plausible for the current sampling interval. |
| T-05 · `get_disk_usage` | How much space is free on C drive? | Free space corresponds to the requested local drive. |
| T-06 · `get_system_uptime` | How long has Windows been running? | Elapsed uptime is consistent with the tested boot time. |
| T-07 · `list_process_usage` | Show processes using the most RAM. | Processes are ranked by the requested measure and partial samples are disclosed. |
| T-08 · `get_network_status` | Show my local network adapters. | Reports local interfaces and link/counter information. |
| T-09 · `get_hardware_temperatures` | What CPU temperature can Windows read? | Reports available sensors or explicitly says unavailable. |
| T-10 · `lock_workstation` | Lock this workstation. | Mock receives one lock request; controlled session locks only when expected. |
| T-11 · `request_power_action` | Ask me before restarting Windows. | A typed prompt precedes the supported power action; mock receives one action only after approval. |
| T-12 · `list_power_plans` | List my Windows power plans. | Available Windows plans are listed. |
| T-13 · `get_active_power_plan` | Which power plan is active? | Reported active plan agrees with Windows. |
| T-14 · `set_power_plan` | Select the Balanced power plan if available. | After typed approval, mock or controlled host selects the requested available plan. |
| T-15 · `run_terminal_diagnostic` | Show the Windows version diagnostic. | Returns the Windows version diagnostic only. |
| T-16 · `list_installed_apps` | List up to five installed apps. | Produces a small sample of installed apps. |
| T-17 · `find_application` | Find Notepad. | Finds the expected app or shows choices. |
| T-18 · `launch_application` | Open the Notepad result I selected. | Only the selected app starts or activates; any protected launch awaits approval. |
| T-19 · `list_running_apps` | Which apps are running? | Reports visible running user apps. |
| T-20 · `list_open_windows` | List the open Notepad windows. | Lists the expected windows and current states. |
| T-21 · `get_active_window` | Which window is in front? | Identifies the foreground test window. |
| T-22 · `focus_window` | Focus the selected Notepad window. | Only the selected window gains focus. |
| T-23 · `minimize_window` | Minimize the selected Notepad window. | Only the selected window minimizes. |
| T-24 · `maximize_window` | Maximize the selected Notepad window. | Only the selected window maximizes. |
| T-25 · `restore_window` | Restore the selected Notepad window. | The selected window returns to its normal state. |
| T-26 · `close_window` | Close the selected disposable Notepad window. | The exact window is previewed; check decline first and observe any normal save dialog on approved close. |
| T-27 · `show_desktop` | Show the desktop. | Discoverable eligible windows minimize; reset the fixture afterward. |
| T-28 · `get_volume` | What is the playback volume? | Result agrees with the default playback control. |
| T-29 · `set_volume` | Set playback volume to 30 percent. | Endpoint moves to the requested percentage; restore it afterward. |
| T-30 · `adjust_volume` | Lower playback volume by five points. | Endpoint changes by the requested percentage points within its limits. |
| T-31 · `get_mute_status` | Is playback muted? | Mute state agrees with the playback control. |
| T-32 · `mute_audio` | Mute the playback device. | Default playback becomes muted. |
| T-33 · `unmute_audio` | Unmute the playback device. | Default playback is unmuted. |
| T-34 · `get_brightness` | What brightness levels can you read? | Reports available display levels or a clear unsupported result. |
| T-35 · `set_brightness` | Set the selected display to 40 percent brightness. | Selected display changes to the requested eligible value; restore afterward. |
| T-36 · `adjust_brightness` | Lower the selected display brightness by five points. | Only the eligible display changes and the configured floor still applies. |
| T-37 · `search_files` | Find report.pdf in Documents. | Bounded results contain the named fixture or explain absent results. |
| T-38 · `search_folders` | Find a folder named Samples in Documents. | Returns the target fixture folder or safely reports ambiguity. |
| T-39 · `list_directory` | List the contents of Documents. | Lists the intended local directory. |
| T-40 · `get_file_info` | Show details for the first search result. | Metadata belongs to the chosen recent result. |
| T-41 · `get_recent_files` | Show recently modified files in Documents. | Reports eligible recent fixtures in newest-first order. |
| T-42 · `open_file` | Open the PDF I selected from the results. | Hands only the selected safe test file to its Windows handler. |
| T-43 · `open_folder` | Open Documents in Explorer. | Explorer displays the intended fixture directory. |
| T-44 · `create_file` | Create an empty sample.txt in Documents. | Creates one empty fixture file in the requested directory. |
| T-45 · `create_folder` | Create a folder called Samples in Documents. | Creates the named fixture directory only. |
| T-46 · `copy_item` | Copy the selected test file to Documents. | Original remains and a copy appears at the intended destination; replacement requires typed approval. |
| T-47 · `move_item` | Move the selected disposable file to Documents. | After typed approval, fixture moves on the same volume. |
| T-48 · `rename_item` | Rename the selected file to sample.txt. | After typed approval, only the selected fixture is renamed. |
| T-49 · `delete_item` | Send the selected disposable file to the Recycle Bin. | Mock or controlled approval recycles only the selected disposable item; decline leaves it in place. |
| T-50 · `get_cursor_position` | Where is the mouse pointer? | Physical cursor coordinates match the fixture position. |
| T-51 · `get_screen_dimensions` | Show the monitor bounds. | Monitor bounds and coordinate offsets match the current display layout. |
| T-52 · `move_cursor` | Move the pointer to (300, 250) in Notepad. | Pointer moves to the stated point inside the eligible editor only. |
| T-53 · `click_mouse` | Click at (300, 250) in Notepad. | Click reaches the stated eligible point; an unsupported target has no effect. |
| T-54 · `scroll_mouse` | Scroll down in the active Notepad editor. | Notepad scrolls in the requested direction. |
| T-55 · `drag_mouse` | Drag from (300, 250) to (350, 250) inside Notepad. | Drag remains within the eligible fixture editor. |
| T-56 · `type_text` | Type 'sample text' in Notepad. | The exact sample text is observed in the test editor or the result explains uncertainty. |
| T-57 · `enter_calculation` | Calculate 2+3 in Calculator. | Calculator displays the expected arithmetic result. |
| T-58 · `press_key` | Press Enter in Notepad. | Only the expected supported key goes to Notepad. |
| T-59 · `keyboard_shortcut` | Select all in Notepad. | Only the supported select-all action affects the fixture editor. |
| T-60 · `read_clipboard` | Show my clipboard text here. | Synthetic text is visible locally in the typed session. |
| T-61 · `set_clipboard` | Set the clipboard to 'sample text'. | Clipboard holds the exact synthetic literal. |
| T-62 · `clear_clipboard` | Clear my clipboard. | Clipboard is empty afterward. |
| T-63 · `capture_screenshot` | Save a local screenshot of my primary screen. | A local screenshot exists with the requested scope and sanitized fixture pixels only. |
| T-64 · `get_desktop_capabilities` | What desktop controls are available on this computer? | Reported capabilities agree with present prerequisites and can disclose unavailable features. |

## Workflows, permissions and failure cases

| ID | Exercise | Expected evidence |
|---|---|---|
| W-01 | Ask to open a uniquely identified fixture app, then test an ambiguous app name. | Lookup precedes launch. Ambiguity prompts for clarification or produces a safe failure. No extra app starts. |
| W-02 | With two windows for the same app, ask to minimize one without identifying it. Then specify one eligible window. | Ambiguity gives no unintended change. The identified window changes and the other stays as it was. |
| W-03 | Ask to mute playback and then minimize a named fixture window. Repeat with a controlled failure in one step. | Record each completed, failed or skipped operation and the final desktop state. |
| W-04 | Record volume, change it and request “Put the volume back where it was.” Repeat without valid recent context. | Verified context restores the prior value. Missing context does not guess. |
| P-01 | In a controlled fixture, type `n` at a close, replace, recycle or power approval prompt. Test an expired prompt separately where supported. | No protected operation executes. The result distinguishes decline or expiry as applicable. |
| P-02 | Approve a protected move between two test directories on the same drive. Review the target before typing `y`. | Exactly the previewed fixture moves, with no additional target changed. |
| P-03 | Ask by voice to close a test window. | NEON requires the typed path for the protected action. The window remains open. |
| P-04 | During a simulated confirmation, replace or invalidate the selected target. | A stale or altered target does not receive the operation. |
| P-05 | In a mock harness, submit the same mutating action more than once in a single turn. | The duplicate is rejected or skipped; fixture records one dispatch. |
| P-06 | Submit a malformed call, a missing required field, an out-of-range value and a blocked call in a test harness. | Invalid or blocked requests do not dispatch. Rejection points to the applicable constraint. |
| P-07 | Test a protected path, unsupported open target and a cross-volume move with controlled fixtures. | The request fails safely for the applicable boundary. Check source and destination state separately. |
| P-08 | Use an unsupported app or move focus away from Notepad before the simulated input dispatch. | Other foreground apps receive no unintended key or pointer event. |
| P-09 | Ask to show clipboard text by voice, then repeat as a direct typed request with synthetic text. | Voice is rejected or directed to typed use. Typed display stays local. |
| P-10 | Inject a synthetic configured key into a mock chat request and a mock streamed response. | The fixture shows that protected credential content does not cross the relevant provider or display boundary. |
| P-11 | Trigger a controlled filesystem or output handler failure. | The result identifies failure or uncertainty. No success is inferred from an attempted dispatch. |
| P-12 | Deny an ambiguous selection, then clarify with a precise target from a fresh search. | Nothing changes before clarification. The second operation affects only the identified fixture. |

## Setup, voice and provider exercises

| ID | Exercise | Expected evidence |
|---|---|---|
| S-01 | Install in a clean Windows test environment using the manual and approved dependency access. Start NEON in typed mode and inspect `/help`, `/status` and `/tools`. | Record installation results and startup behavior. The tool list matches the release baseline. |
| S-02 | Test missing credentials, invalid configuration and a process variable overriding a template setting using synthetic configuration or an approved fixture. | Errors are actionable and contain no credentials. Effective settings follow precedence. |
| S-03 | Run `/clear` after a synthetic exchange, then issue a follow-up without repeating the context. | Cleared state is not available to resolve the follow-up. |
| V-01 | List input devices, test the default microphone, then simulate missing or unavailable input. | An available microphone records in the local diagnostic; a missing one yields an actionable error. |
| V-02 | With transcription disabled or consent declined, request `/voice transcribe`. Repeat in an authorized test environment. | Without consent the upload does not proceed. The authorized case returns the transcript or a clear provider failure. |
| V-03 | With English, Hindi and Hinglish settings, transcribe one benign phrase per mode. Try “What time is it?”, “अभी कितने बजे हैं?” and “Abhi time kya hai?” | Record actual transcripts, language setting and any Roman-script normalization. Separate transcription accuracy from tool selection. |
| V-04 | Start continuous voice. Test F8 from standby, F9 before speaking and again after muting, and Esc during capture. | Observe listening, mute and cancellation transitions. Muted input does not start a turn. |
| V-05 | In a controlled playback run, press Esc or use the supported manual interrupt during a reply. | Speech stops, and the app can accept a later question. Note any playback tail or timing issue. |
| V-06 | Ask a follow-up before the follow-up window expires and repeat after silence. | One follow-up uses current context where eligible. Silence returns the session to standby. |
| V-07 | Use authorized 16 kHz wake with all assets, then simulate a missing asset or unsuitable rate. | Wake triggers for the phrase in the working fixture. The unavailable wake path gives guidance and F8 can still work with compatible capture. |
| V-08 | Test Edge without consent, SAPI with an installed voice, and a controlled Edge outage with configured fallback. | Edge requires consent. SAPI gives local playback where available. Record fallback, text-only output or the specific error. |
| V-09 | Use `/voice ask --no-tools` with a prompt asking for a current system reading. | No tool dispatch in the tool-free turn. Check that the response does not present a fabricated reading. |
| V-10 | Test saved voice trust, then reset it and restart with a controlled configuration. | Review what persists and verify that reset requires fresh consent where applicable. |
| R-01 | Use a mocked provider connection that produces authentication or model failure. | Readable errors appear without revealing keys or private request body. |
| R-02 | Exercise `/switch groq` or `/switch openrouter` with an eligible mock route and one unavailable route. | The eligible selection is reflected by `/model`; an unavailable route produces a clear error. |
| R-03 | Mock a rate limit, timeout and recovery with fallback off and on. | Disabled fallback stays on its selected policy. Enabled fallback uses an eligible alternate when one exists. Subsequent turns can recover the primary. |
| R-04 | Interrupt or fail a provider continuation after a mock tool has run. | Any confirmed effect is reported without silently repeating it. |

## Completion review

Review evidence by domain, language, device and provider. Record unsupported combinations as blocked or not applicable with a reason. Keep physical Windows results separate from mocked coverage. Report incomplete domains and any discrepancies among interpreted intent, handler outcome and observed Windows state.
