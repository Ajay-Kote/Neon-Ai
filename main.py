"""Interactive terminal interface for NEON."""

import logging
from math import ceil
from pathlib import Path

from pydantic import BaseModel
from rich.console import Console

from neon.core.agent import NeonAgent, ToolSequenceError
from neon.core.config import ConfigurationError, load_settings
from neon.llm.base import ProviderError
from neon.llm.router import LLMRouter, RoutedProvider
from neon.security.permissions import PermissionPolicy
from neon.tools.builtin import create_tool_registry
from neon.tools.execution import JsonlToolAudit, ToolExecutor
from neon.tools.registry import RegisteredTool
from neon.tools.readings import format_readings
from neon.utils.provider_audit import ProviderAudit
from neon.voice.cli import VoiceCommands

HELP = """\
/help             Show available commands
/clear            Reset conversation history
/providers        List registered providers and their status
/model            Show the active provider and model
/switch PROVIDER  Select gemini, groq, or openrouter
/auto on          Enable automatic fallback for this session
/auto off         Disable automatic fallback for this session
/status           Show the model and fallback configuration
/tools            List local tools and their permissions
/voice status     Show microphone configuration and activation state
/voice devices    List input devices
/voice test       Run a bounded microphone diagnostic
/voice on         Enable voice diagnostics for this session
/voice off        Disable voice diagnostics for this session
/voice stt status Show cloud transcription configuration and authorization
/voice stt on     Request cloud transcription authorization for this session
/voice stt off    Revoke cloud transcription authorization
/voice stt language <auto|en|hi|hinglish>  Set the transcription language for this session
/voice transcribe [--seconds SECONDS]      Record once and display a cloud transcription
/exit             Exit NEON"""

FALLBACK_NOTICE = (
    "Automatic fallback can send recent conversation text and the current request to another "
    "cloud provider. Use /clear to remove local conversation history before sharing a new request."
)


def main() -> int:
    console = Console()

    def show_provider_error(exc: ProviderError) -> None:
        message = str(exc)
        if exc.retry_after is not None and 0 < exc.retry_after <= 86400:
            message += f" Retry guidance: wait at least {ceil(exc.retry_after)} seconds."
        console.print(message, markup=False, highlight=False, style="yellow")

    def confirm_tool(tool: RegisteredTool, arguments: BaseModel) -> bool:
        console.print(f"Allow {tool.name}? {tool.description}", markup=False)
        console.print(arguments.model_dump_json(), markup=False, highlight=False)
        return console.input("Run this tool? [y/N] ").strip().lower() == "y"

    try:
        settings = load_settings()
        voice = VoiceCommands(settings, console)
        logging.getLogger("neon").setLevel(settings.LOG_LEVEL)
        logs = Path(__file__).resolve().parent / "logs"
        provider = LLMRouter().create(settings, routed=True, audit=ProviderAudit(logs / "provider-requests.jsonl"))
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
            registry = create_tool_registry()
            executor = ToolExecutor(
                registry, PermissionPolicy(confirm_tool), JsonlToolAudit(logs / "tool-executions.jsonl")
            )
            agent = NeonAgent(provider, executor=executor, response_style=settings.NEON_RESPONSE_STYLE)
            console.print("NEON is ready. Type /help for commands.", style="bold cyan")
            while True:
                text = console.input("[bold cyan]You[/]> ").strip()
                if not text:
                    continue
                if text == "/exit":
                    break
                if text == "/help":
                    console.print(HELP)
                elif text == "/clear":
                    agent.clear()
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
                    for entry in provider.providers():
                        selected = " (active)" if entry.name == provider.active_name else ""
                        console.print(
                            f"{entry.name}{selected} · {entry.model or '(unset)'} · {entry.status}", markup=False
                        )
                elif text == "/tools":
                    for tool in registry.discover():
                        state = "" if tool.enabled else " (disabled)"
                        console.print(
                            f"{tool.name}{state} · {tool.permission.value} · {tool.description}", markup=False
                        )
                elif text.startswith("/switch ") and isinstance(provider, RoutedProvider):
                    name = text.split(maxsplit=1)[1].lower()
                    try:
                        provider.switch(name)
                    except ProviderError as exc:
                        show_provider_error(exc)
                    else:
                        console.print(f"Provider {provider.active_name} · Model {provider.model}", markup=False)
                        console.print("Future messages may send recent conversation text to this provider.")
                elif text in {"/auto on", "/auto off"} and isinstance(provider, RoutedProvider):
                    enabled = text == "/auto on"
                    if enabled:
                        console.print(FALLBACK_NOTICE, style="yellow")
                    provider.set_fallback(enabled)
                    console.print(f"Automatic fallback {'enabled' if enabled else 'disabled'} for this session.")
                elif text == "/voice" or text.startswith("/voice "):
                    voice.handle(text.removeprefix("/voice").strip())
                elif text.startswith("/"):
                    console.print("Unknown command. Use /help to list commands.", style="yellow")
                else:
                    try:
                        response = agent.respond(text)
                    except ToolSequenceError as exc:
                        show_provider_error(exc)
                        succeeded = sum(result.ok for result in exc.results)
                        console.print(
                            f"Tool results retained for this turn · {succeeded} succeeded · "
                            f"{len(exc.results) - succeeded} did not succeed."
                        )
                        readings = format_readings(exc.results, text, detailed=settings.NEON_RESPONSE_STYLE == "detailed")
                        if readings:
                            console.print(readings, markup=False, highlight=False)
                    except ProviderError as exc:
                        show_provider_error(exc)
                    else:
                        label = "NEON"
                        if response.provider_name:
                            label += f" · {response.provider_name} · {response.model_name}"
                        console.print(label, markup=False, style="bold cyan")
                        console.print(response.user_text, markup=False, highlight=False)
        finally:
            voice.close()
            provider.close()
    except (ConfigurationError, ProviderError) as exc:
        console.print(str(exc), markup=False, highlight=False, style="red")
        return 1
    except (KeyboardInterrupt, EOFError):
        console.print()
    console.print("Goodbye.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
