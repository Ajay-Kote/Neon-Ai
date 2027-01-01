"""Memory must not exist before consent or flow into provider context."""

import json
import os
from pathlib import Path
from unittest.mock import Mock

import pytest

import main
from neon.core.config import Settings
from neon.llm.base import LLMResponse
from neon.memory.cli import handle_memory_command
from neon.memory.store import MemoryError, MemoryStore, RETENTION_DAYS


@pytest.fixture
def store(tmp_path):
    return MemoryStore(tmp_path / "private" / "memory.sqlite3", clock=lambda: 1000)


def test_disabled_commands_do_not_create_storage(store):
    for command in ("status", "list", "export", "disable", "forget project", "clear confirm", "set project neon hello"):
        handle_memory_command("/memory " + command, store)
    assert not store.path.parent.exists()


def test_explicit_consent_persists_and_disable_preserves_entries(store):
    store.enable()
    store.set("preference", "Editor", "VS Code")
    reopened = MemoryStore(store.path, clock=store.clock)
    assert reopened.status()
    assert reopened.entries()[0].key == "editor"
    assert reopened.entries()[0].value == "VS Code"
    reopened.set("preference", "editor", "Notepad")
    assert len(store.entries()) == 1
    assert store.entries()[0].value == "Notepad"
    reopened.disable()
    assert not store.status()
    with pytest.raises(MemoryError, match="disabled"):
        store.set("routine", "morning", "Read notes")
    assert reopened.entries()[0].value == "Notepad"
    assert reopened.forget("editor")
    assert not reopened.forget("editor")
    reopened.enable()
    assert reopened.status() and reopened.entries() == []


def test_expiration_at_boundary_and_renewal(store):
    store.enable()
    store.set("project", "neon", "One")
    later = MemoryStore(store.path, clock=lambda: 1000 + RETENTION_DAYS * 86400 - 1)
    assert later.entries()
    later.set("project", "renewed", "Two")
    expired = MemoryStore(store.path, clock=lambda: 1000 + RETENTION_DAYS * 86400)
    assert [entry.key for entry in expired.entries()] == ["renewed"]


@pytest.mark.parametrize("kind,key,value", [
    ("invalid", "valid", "x"), ("project", "bad name", "x"), ("project", "x"*65, "x"),
    ("project", "password", "x"), ("project", "api-key", "x"), ("project", "token", "x"),
    ("project", "valid", ""), ("project", "valid", "x"*1001), ("project", "valid", "\x1b[31m"),
    ("project", "valid", "\u202e"), ("project", "valid", "line\nbreak"),
])
def test_invalid_input_never_stored(store, kind, key, value):
    store.enable()
    with pytest.raises(MemoryError):
        store.set(kind, key, value)
    assert store.entries() == []


def test_sql_is_data_and_clear_confirmation(store):
    store.enable()
    payload = "'; DROP TABLE consent; --"
    store.set("routine", "literal", payload)
    assert json.loads(handle_memory_command("/memory export", store))[0]["value"] == payload
    assert "confirm" in handle_memory_command("/memory clear", store)
    assert len(store.entries()) == 1
    assert "confirm" in handle_memory_command("/memory clear yes", store)
    assert len(store.entries()) == 1
    handle_memory_command("/memory clear confirm", store)
    assert store.entries() == [] and store.status()


def test_capacity(store, monkeypatch):
    monkeypatch.setattr("neon.memory.store.MAX_ITEMS", 2)
    store.enable()
    store.set("project", "one", "1")
    store.set("project", "two", "2")
    with pytest.raises(MemoryError, match="full"):
        store.set("project", "three", "3")
    store.set("project", "two", "updated")
    assert len(store.entries()) == 2


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode ownership")
def test_store_private_modes_and_refuses_shared_storage(store):
    store.enable()
    assert store.path.stat().st_mode & 0o077 == 0
    assert store.path.parent.stat().st_mode & 0o077 == 0
    store.path.chmod(0o644)
    with pytest.raises(MemoryError, match="private"):
        store.status()


def test_refuses_linked_database(store):
    store.enable()
    target = store.path.parent / "target"
    store.path.rename(target)
    try:
        store.path.symlink_to(target)
    except OSError:
        pytest.skip("Symlink creation not available")
    with pytest.raises(MemoryError, match="links"):
        store.status()


def test_cli_memory_commands_are_not_sent_to_provider(monkeypatch, store):
    console = Mock()
    console.input.side_effect = [
        "/memory enable", "/memory set project neon private-project-text",
        "/memory list", "/memory export", "Hello", "/memory disable", "/exit",
    ]
    monkeypatch.setattr(main, "Console", lambda: console)
    monkeypatch.setattr(main, "default_store", lambda: store)
    monkeypatch.setattr(main, "load_settings", lambda: Settings(LLM_PROVIDER="test"))
    provider = Mock(model="test-model")
    provider.generate.return_value = LLMResponse(text="Hi")
    router = Mock()
    router.create.return_value = provider
    monkeypatch.setattr(main, "LLMRouter", lambda: router)
    assert main.main() == 0
    assert provider.generate.call_count == 1
    assert "private-project-text" not in repr(provider.generate.call_args)
    assert "private-project-text" in repr(console.print.call_args_list)
    assert not store.status()


def test_corrupt_file_fails_closed(store):
    store.enable()
    store.path.write_bytes(b"not sqlite private contents")
    result = handle_memory_command("/memory list", store)
    assert "unavailable" in result
    assert "private contents" not in result
