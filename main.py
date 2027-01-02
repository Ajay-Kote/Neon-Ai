"""Interactive terminal interface for NEON."""

import argparse
import asyncio
import logging
import sys
from math import ceil
from pathlib import Path

from pydantic import BaseModel
from rich.console import Console

from neon.core.agent import NeonAgent, ToolSequenceError, action_outcome, action_results
from neon.core.config import ConfigurationError, load_settings
from neon.intent.router import IntentRouter
from neon.desktop.applications.feedback import format_application_launches
from neon.desktop.filesystem.workflow import format_file_outcomes
from neon.desktop.output.feedback import format_output_outcomes
from neon.desktop.windows.feedback import format_window_outcomes
from neon.llm.base import FALLBACK_ERRORS, ProviderError
from neon.llm.router import LLMRouter, RoutedProvider
from neon.llm.voice_budget import voice_request_budget
from neon.security.permissions import PermissionPolicy
from neon.tools.builtin import create_tool_registry
from neon.tools.execution import JsonlToolAudit, ToolExecutor
from neon.tools.registry import RegisteredTool
from neon.tools.readings import format_readings
from neon.utils.provider_audit import ProviderAudit
from neon.vision.cli import VisionCommands
from neon.communication.cli import CommunicationCommands
from neon.research.cli import ResearchCommands
from neon.memory.cli import MemoryCommands
from neon.voice.cli import VoiceCommands
from neon.voice.errors import RecordingCancelled
from neon.voice.tts.language import TerminalLanguage, query_language
from neon.voice.pipeline import VoiceAnswer, strip_terminal_controls

HELP = """\
/help             Show available commands
/clear            Reset conversation history and revoke local memory consent
/providers        List registered providers and their status
/model            Show the active provider and model
/switch PROVIDER  Select gemini, groq, or openrouter
/auto on          Enable automatic fallback for this session
/auto off         Disable automatic fallback for this session
/status           Show the model and fallback configuration
/tools            List local tools and their permissions
/vision help      Local vision and controlled practice commands
/comm help        Typed Gmail, Calendar, media and local practice previews
/web help         Anonymous research, local form and download practice
/memory help      Explicit opt-in local persistent preferences
/voice status     Show microphone configuration and activation state
/voice devices    List input devices
/voice start      Start voice mode and listen for the first question
/voice stop       Return to typed chat
/voice test       Run a bounded microphone diagnostic
/voice on         Enable voice diagnostics for this session
/voice off        Disable voice diagnostics for this session
/voice stt status Show cloud transcription configuration and authorization
/voice stt on     Request cloud transcription authorization for this session
/voice stt off    Revoke cloud transcription authorization
/voice wake on|off|status              Control local Hey NEON wake-word detection
/voice wake autostart on|off           Control wake listening at future startups
/voice wake sensitivity [value|reset]  Show, set, or reset the wake score threshold
/voice wake debug on|off               Show live scores, mic levels and frame counts
/voice wake calibrate                  Measure wake scores with six local practice phrases
/voice continuous on|off|status       Control follow-ups after spoken wake turns
/voice barge on|off|status|interrupt  Control manual speech interruption
/voice trust on|off|status|reset       Manage saved local voice permissions
/voice stt language <auto|en|hi|hinglish>  Set the transcription language for this session
/voice transcribe [--seconds SECONDS]      Record once and display a cloud transcription
/voice tts help   Show speech output, provider and playback controls
/voice speak TEXT Speak explicitly supplied text
/voice ask        Record one question and send the transcript to NEON's active chat provider
/voice ask --no-tools   Stream a voice answer for this turn without tool access
/voice vad status|on|off  Inspect or select speech-ended recording for /voice ask
/voice pipeline status  Show voice interaction state and timing
/voice pipeline stop    Stop the current spoken reply
/voice reply on|off     Enable or disable speech for /voice ask responses
/voice perf status|last|summary|reset  Inspect local voice performance
/voice stt benchmark [MODE ...]        Compare STT modes on one approved recording
/exit             Exit NEON"""

FALLBACK_NOTICE = (
    "Automatic fallback can send recent conversation text and the current request to another "
    "cloud provider. Use /clear to remove local conversation history before sharing a new request."
)


async def read_launch_confirmation(prompt, *, seconds: float = 20, action: str = "launch") -> str:
    try:
        async with asyncio.timeout(seconds):
            answer = await prompt(f"Run this {action} within {seconds:g}s? [y/N] ")
    except TimeoutError:
        return "expired"
    except (EOFError, KeyboardInterrupt, asyncio.CancelledError):
        return "cancelled"
    return "approved" if answer.strip().lower() == "y" else "denied"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NEON interactive terminal")
    parser.add_argument("--voice", action="store_true", help="start in voice mode")
    args = parser.parse_args(argv or [])
    console = Console()
    provider_labels = {"gemini": "Gemini", "groq": "Groq", "openrouter": "OpenRouter"}
    deferred_transitions: list[str] | None = None

    def show_provider_transition(previous: str, current: str, reason: str) -> None:
        detail = reason if reason in {"Primary provider recovered", "Primary recovered"} else f"Reason: {reason}"
        message = f"↳ {provider_labels.get(previous, previous)} → {provider_labels.get(current, current)} · {detail}"
        if deferred_transitions is None:
            console.print(message, markup=False, highlight=False)
        else:
            deferred_transitions.append(message)

    def show_provider_error(exc: ProviderError) -> None:
        message = str(exc)
        if exc.retry_after is not None and 0 < exc.retry_after <= 86400:
            message += f" Retry guidance: wait at least {ceil(exc.retry_after)} seconds."
        console.print(message, markup=False, highlight=False, style="yellow")

    def confirm_tool(tool: RegisteredTool, arguments: BaseModel) -> bool:
        def confirm() -> bool:
            console.print(f"Allow {tool.name}? {tool.description}", markup=False)
            if tool.confirmation_label is not None:
                label = tool.confirmation_label(arguments)
                if label is None:
                    console.print("Find a unique target for the requested action.", markup=False)
                    return False
                console.print(label, markup=False, highlight=False)
                if tool.request_permission is not None:
                    from prompt_toolkit import PromptSession

                    action = {"filesystem": "file operation", "power": "power operation"}.get(
                        tool.category, "window close" if tool.name == "close_window" else "launch",
                    )
                    decision = asyncio.run(read_launch_confirmation(PromptSession().prompt_async, action=action))
                    if decision in ("expired", "cancelled"):
                        console.print(f"Confirmation {decision}.", markup=False)
                    return decision == "approved"
            else:
                console.print(arguments.model_dump_json(), markup=False, highlight=False)
            return console.input("Run this tool? [y/N] ").strip().lower() == "y"

        with voice.pipeline.typed_permission():
            return voice.confirm_in_terminal(confirm)

    try:
        settings = load_settings()
        voice = VoiceCommands(settings, console)
        vision = VisionCommands(console)
        communication = CommunicationCommands(console)
        research = ResearchCommands(console)
        memory = MemoryCommands(console)
        logging.getLogger("neon").setLevel(settings.LOG_LEVEL)
        logs = Path(__file__).resolve().parent / "logs"
        provider_audit = ProviderAudit(logs / "provider-requests.jsonl")
        provider = LLMRouter().create(settings, routed=True, audit=provider_audit,
                                      on_transition=show_provider_transition)
        try:
            if settings.LLM_FALLBACK_ENABLED:
                console.print(FALLBACK_NOTICE, style="yellow")
            try:
                provider.validate_model()
            except ProviderError as exc:
                show_provider_error(exc)
            else:
                if isinstance(provider, RoutedProvider):
                    console.print(f"Provider {provider.active_name} · Model {provider.model}", markup=False)
            registry = create_tool_registry(
                minimum_brightness=settings.NEON_MIN_BRIGHTNESS,
                file_search_entries=settings.NEON_FILE_SEARCH_MAX_ENTRIES,
                file_search_seconds=settings.NEON_FILE_SEARCH_SECONDS,
                screenshot_directory=settings.NEON_SCREENSHOT_DIRECTORY,
            )
            executor = ToolExecutor(
                registry, PermissionPolicy(confirm_tool, confirm_low_risk=settings.NEON_CONFIRM_ALL_APP_LAUNCHES),
                JsonlToolAudit(logs / "tool-executions.jsonl")
            )
            intent = IntentRouter(settings.NEON_INTENT_MODEL_DIR, mode=settings.NEON_INTENT_ROUTING_MODE,
                                  observer=provider_audit.diagnostic)
            agent = NeonAgent(provider, executor=executor, response_style=settings.NEON_RESPONSE_STYLE,
                              intent_router=intent, max_history_turns=settings.NEON_CONTEXT_MAX_TURNS,
                              max_history_bytes=settings.NEON_CONTEXT_HISTORY_BYTES,
                              recent_history_turns=settings.NEON_CONTEXT_RECENT_TURNS,
                              compact_tool_results=settings.NEON_COMPACT_TOOL_RESULTS)

            def respond(text: str, *, voice_turn: bool = False, stream_observer=None) -> str | VoiceAnswer | None:
                nonlocal deferred_transitions
                printed_stream = False
                terminal = TerminalLanguage(query_language(text))
                previous_results = agent.last_tool_results

                def action_feedback(feedback: str) -> None:
                    console.print(feedback, markup=False, highlight=False)
                    if voice_turn:
                        voice.speak_action_preview(text, feedback)

                def on_text(delta):
                    nonlocal printed_stream, deferred_transitions
                    if not printed_stream:
                        console.print("NEON", style="bold cyan")
                        printed_stream = True
                        deferred_transitions = []
                    rendered = terminal.render(strip_terminal_controls(delta), final=False)
                    if rendered:
                        console.print(rendered, end="", markup=False, highlight=False, soft_wrap=True)
                    stream_observer(delta)

                try:
                    if voice_turn:
                        with voice_request_budget(
                            settings.NEON_VOICE_AI_ATTEMPT_SECONDS, settings.NEON_VOICE_AI_BUDGET_SECONDS,
                            settings.NEON_VOICE_AI_MAX_RETRIES,
                        ):
                            try:
                                response = agent.respond(
                                    text, voice_turn=True, concise_voice=settings.NEON_VOICE_CONCISE_REPLIES,
                                    recover_tool_results=True, text_stream=on_text if stream_observer is not None else None,
                                    check_cancelled=voice.check_turn_cancelled,
                                    action_feedback=action_feedback,
                                )
                            finally:
                                if printed_stream:
                                    pending = terminal.render("")
                                    if pending:
                                        console.print(pending, markup=False, highlight=False, soft_wrap=True)
                                    else:
                                        console.print()
                                if deferred_transitions is not None:
                                    for message in deferred_transitions:
                                        console.print(message, markup=False, highlight=False)
                                    deferred_transitions = None
                    else:
                        response = agent.respond(text, action_feedback=action_feedback)
                except RecordingCancelled:
                    if agent.last_tool_results is not previous_results:
                        for result in action_results(agent.last_tool_results):
                            console.print(f"{result.name.replace('_', ' ').capitalize()} — {action_outcome(result)}",
                                          markup=False, highlight=False)
                    raise
                except ToolSequenceError as exc:
                    show_provider_error(exc)
                    actions = action_results(exc.results)
                    console.print(
                        f"Retained {len(exc.results)} tool results from this turn."
                    )
                    readings = format_readings(exc.results, text, detailed=settings.NEON_RESPONSE_STYLE == "detailed")
                    if readings:
                        console.print(terminal.render(readings), markup=False, highlight=False)
                    files = format_file_outcomes(exc.results, text)
                    if files is not None:
                        displayed, spoken = files
                        console.print(terminal.render(displayed), markup=False, highlight=False)
                        return VoiceAnswer(spoken, "Partially completed")
                    launches = format_application_launches(exc.results, text)
                    output = format_output_outcomes(exc.results, text)
                    if output:
                        console.print(terminal.render(output), markup=False, highlight=False)
                        return VoiceAnswer(output, "Partially completed")
                    windows = format_window_outcomes(exc.results, text)
                    if windows:
                        console.print(terminal.render(windows), markup=False, highlight=False)
                        return VoiceAnswer(windows, "Partially completed")
                    if launches:
                        console.print(terminal.render(launches), markup=False, highlight=False)
                        return VoiceAnswer(launches, "Partially completed")
                    for result in actions:
                        console.print(f"{result.name.replace('_', ' ').capitalize()} — {action_outcome(result)}",
                                      markup=False, highlight=False)
                    if voice_turn:
                        return VoiceAnswer(
                            "The conversation stopped after tools ran. Check the terminal for their outcomes.",
                            "Partially completed" if any(result.ok for result in exc.results) else "Failed",
                        )
                except ProviderError as exc:
                    show_provider_error(exc)
                    if voice_turn:
                        if exc.category in FALLBACK_ERRORS | {"unavailable", "authentication", "configuration", "billing"}:
                            return VoiceAnswer("The conversation provider is unavailable.", "Provider unavailable")
                        return VoiceAnswer("The conversation request failed.", "Failed")
                else:
                    label = "NEON"
                    if response.provider_name:
                        label += f" · {response.provider_name} · {response.model_name}"
                    if not printed_stream:
                        console.print(label, markup=False, style="bold cyan")
                        console.print(terminal.render(response.user_text), markup=False, highlight=False)
                    speech = response.user_text if response.spoken_presentation is None else response.spoken_presentation
                    if response.voice_outcome or not speech:
                        return VoiceAnswer(speech, response.voice_outcome or "Completed")
                    return speech
                return None

            voice.bind_agent(
                lambda text: respond(text, voice_turn=True),
                lambda: (
                    provider.active_name if isinstance(provider, RoutedProvider) else settings.LLM_PROVIDER,
                    provider.model,
                ),
                stream_respond=lambda text, observer: respond(text, voice_turn=True, stream_observer=observer),
                cancel_application_clarification=agent.cancel_application_clarification,
            )
            voice.restore_trust(arm_wake=not args.voice)
            console.print("NEON is ready. Type /help for commands.", style="bold cyan")
            if args.voice:
                voice.handle("start")
            while True:
                text = voice.read_input()
                if not text:
                    continue
                if text.startswith("/"):
                    agent.cancel_application_clarification()
                if text == "/exit":
                    break
                if text == "/help":
                    console.print(HELP)
                elif text == "/clear":
                    agent.clear()
                    vision.clear()
                    communication.clear()
                    research.clear()
                    memory.clear()
                    voice.pipeline.last_transcript = None
                    console.print("Conversation cleared.")
                elif text in {"/model", "/status"}:
                    active = provider.active_name if isinstance(provider, RoutedProvider) else settings.LLM_PROVIDER
                    console.print(f"Provider {active} · Model {provider.model}", markup=False)
                    if text == "/status" and isinstance(provider, RoutedProvider):
                        mode = "on" if provider.fallback_enabled else "off"
                        order = " → ".join(provider.fallback_order) or "(empty)"
                        console.print(f"Automatic fallback {mode} · Order {order}", markup=False)
                        model_mode = "on" if provider.model_fallback_enabled else "off"
                        console.print(f"OpenRouter model fallback {model_mode}", markup=False)
                elif text == "/providers" and isinstance(provider, RoutedProvider):
                    if provider.last_switch_reason:
                        console.print(f"Last automatic switch · {provider.last_switch_reason}", markup=False)
                    for entry in provider.providers():
                        selected = " (active)" if entry.name == provider.active_name and entry.model == provider.model else ""
                        remaining = f" ({ceil(entry.cooldown_remaining)} s remaining)" if entry.cooldown_remaining else ""
                        console.print(
                            f"{entry.name}{selected} · {entry.model or '(unset)'} · {entry.status}{remaining}", markup=False
                        )
                        if entry.capacity is not None:
                            capacity = entry.capacity
                            for metric, used, remaining in zip(("RPM", "TPM", "RPD"), capacity.used, capacity.remaining):
                                console.print(f"  {metric} · {used:,} locally observed · {remaining:,} local capacity left",
                                              markup=False)
                            if capacity.reasons:
                                wait = f" · estimated recovery {ceil(capacity.recovery_seconds)} s" if capacity.recovery_seconds else ""
                                console.print(f"  Local limits · {', '.join(capacity.reasons)}{wait}", markup=False)
                elif text == "/tools":
                    for tool in registry.discover():
                        state = "" if tool.enabled else " (disabled)"
                        console.print(
                            f"{tool.name}{state} · {tool.permission.value} · {tool.description}", markup=False
                        )
                elif text.startswith("/switch ") and isinstance(provider, RoutedProvider):
                    name = text.split(maxsplit=1)[1].lower()
                    previous = provider.active_name
                    try:
                        provider.switch(name)
                    except ProviderError as exc:
                        show_provider_error(exc)
                    else:
                        if provider.active_name != previous:
                            voice.conversation_route_changed()
                        console.print(f"Provider {provider.active_name} · Model {provider.model}", markup=False)
                        console.print("Future messages may send recent conversation text to this provider.")
                elif text in {"/auto on", "/auto off"} and isinstance(provider, RoutedProvider):
                    enabled = text == "/auto on"
                    if enabled:
                        console.print(FALLBACK_NOTICE, style="yellow")
                    if provider.fallback_enabled != enabled:
                        voice.conversation_route_changed()
                    provider.set_fallback(enabled)
                    console.print(f"Automatic fallback {'enabled' if enabled else 'disabled'} for this session.")
                elif text == "/vision" or text.startswith("/vision "):
                    vision.handle(text.removeprefix("/vision").strip())
                elif text == "/comm" or text.startswith("/comm "):
                    communication.handle(text.removeprefix("/comm").strip())
                elif text == "/web" or text.startswith("/web "):
                    research.handle(text.removeprefix("/web").strip())
                elif text == "/memory" or text.startswith("/memory "):
                    memory.handle(text.removeprefix("/memory").strip())
                elif text == "/voice" or text.startswith("/voice "):
                    voice.handle(text.removeprefix("/voice").strip())
                elif text.startswith("/"):
                    console.print("Unknown command. Use /help to list commands.", style="yellow")
                else:
                    respond(text)
        finally:
            try:
                vision.clear()
                communication.clear()
                research.clear()
                memory.clear()
                voice.close()
            finally:
                provider.close()
    except (ConfigurationError, ProviderError) as exc:
        console.print(str(exc), markup=False, highlight=False, style="red")
        return 1
    except (KeyboardInterrupt, EOFError):
        console.print()
    console.print("Goodbye.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
