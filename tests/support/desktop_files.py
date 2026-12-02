"""Desktop files fixtures and helpers."""

import os
import stat
from contextlib import contextmanager
from datetime import datetime, time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import pytest

from neon.core.agent import NeonAgent
from neon.desktop.filesystem import discovery as files
from neon.desktop.filesystem import native as windows_files
from neon.llm.base import LLMResponse, ToolCall
from neon.security.permissions import PermissionPolicy
from neon.tools.builtin import create_tool_registry
from neon.tools.execution import ToolExecutor


@pytest.fixture
def host(monkeypatch):
    with TemporaryDirectory(prefix="neon-test-files-", dir=Path.cwd()) as temporary:
        root = Path(temporary)
        folders = {name: root / name for name in windows_files.KNOWN_FOLDERS}
        for folder in folders.values():
            folder.mkdir()
        inaccessible = set()
        visits = []

        @contextmanager
        def pin(path):
            visits.append(path)
            if path in inaccessible:
                raise PermissionError
            metadata = path.lstat()
            if stat.S_ISLNK(metadata.st_mode):
                raise OSError("Reparse point")
            yield metadata

        shell = Mock()
        monkeypatch.setattr(windows_files, "known_folders", lambda: folders)
        monkeypatch.setattr(windows_files, "local_drives", lambda: {root.anchor.upper()})
        monkeypatch.setattr(windows_files, "pinned_path", pin)
        monkeypatch.setattr(windows_files, "shell_open", shell)
        monkeypatch.setattr(files.FileDiscovery, "_windows", staticmethod(lambda: None))
        yield folders, shell, inaccessible, visits


def put(folder, name, content=b"data", *, modified=None):
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    if modified is not None:
        timestamp = datetime.combine(modified, time(12)).timestamp()
        os.utime(path, (timestamp, timestamp))
    return path


def make_agent(*responses, entries=4000):
    provider = Mock()
    provider.generate.side_effect = responses
    audit = Mock()
    registry = create_tool_registry(file_search_entries=entries)
    executor = ToolExecutor(registry, PermissionPolicy(), audit)
    return NeonAgent(provider, executor=executor), provider, executor, audit


def native(tool_name, **arguments):
    return LLMResponse(tool_calls=(ToolCall(name=tool_name, arguments=arguments),))


def grouped(*steps):
    return native("desktop_plan", actions=[
        {"name": name, "arguments": arguments, "evidence": evidence}
        for name, arguments, evidence in steps
    ])
