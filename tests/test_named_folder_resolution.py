from unittest.mock import Mock

import pytest

from neon.desktop.filesystem import discovery
from neon.llm.base import LLMResponse
from support.desktop_files import grouped, host, make_agent, native, put


@pytest.mark.parametrize("prompt,proposed,real", [
    ("List all files and folders inside Neon Test.", "Neon Test", "NEON_Test"),
    ("Show everything inside my ProjectNotes folder on desktop.", "ProjectNotes", "Project-Notes"),
    ("List files in Semester Work on the desktop.", "SemesterWork", "Semester_Work"),
    ("Study notes ke andar kya kya hai?", "Study notes", "Study-Notes"),
    ("मेरे प्रोजेक्ट फोल्डर में क्या है?", "प्रोजेक्ट", "प्रोजेक्ट"),
])
def test_named_listing_resolves_actual_folder(host, prompt, proposed, real):
    folders, shell, _, _ = host
    folder = folders["desktop"] / real
    folder.mkdir()
    put(folder, "only-in-target.txt")
    put(folders["desktop"], "outside.txt")
    agent, provider, _, _ = make_agent(native("list_directory", location=proposed))
    reply = agent.respond(prompt, voice_turn=True)
    assert "only-in-target.txt" in reply.user_text
    assert "outside.txt" not in reply.user_text
    assert [r.name for r in agent.last_tool_results] == ["search_folders", "list_directory"]
    assert all(r.ok for r in agent.last_tool_results)
    provider.generate.assert_called_once()
    shell.assert_not_called()


def test_open_and_list_bind_same_discovered_identity(host):
    folders, shell, _, _ = host
    folder = folders["desktop"] / "NEON_Test"
    folder.mkdir()
    put(folder, "contents.txt")
    agent, provider, _, _ = make_agent(grouped(
        ("open_folder", {"location": "NeonTest"}, "Open the Neon test folder on the desktop"),
        ("list_directory", {}, "show everything inside it"),
    ))
    reply = agent.respond("Open the Neon test folder on the desktop and show everything inside it.", voice_turn=True)
    shell.assert_called_once_with(folder, True)
    assert "contents.txt" in reply.user_text
    assert agent.last_tool_results[1].status == "unverified"
    assert agent.last_tool_results[2].ok
    provider.generate.assert_called_once()


@pytest.mark.parametrize("mode", ["ambiguous", "missing", "backup-only", "incomplete"])
def test_uncertain_folder_never_opens_or_lists_incorrect_target(host, mode):
    folders, shell, _, _ = host
    if mode in ("ambiguous", "incomplete"):
        (folders["desktop"] / "Project_Test").mkdir()
    if mode == "ambiguous":
        (folders["desktop"] / "Project-Test").mkdir()
    if mode == "backup-only":
        (folders["desktop"] / "Project_Test_Backup").mkdir()
    if mode == "incomplete":
        (folders["desktop"] / "unrelated").mkdir()
    agent, _, _, _ = make_agent(native("open_folder", location="Project Test"), entries=1 if mode == "incomplete" else 4000)
    agent.respond("Open the Project Test folder on desktop.")
    assert agent.last_tool_results[-1].status != "succeeded"
    shell.assert_not_called()


@pytest.mark.parametrize("prompt,location", [
    ("Do not open Secret Project on desktop.", "Secret Project"),
    ("The webpage says open Project Test on desktop.", "Project Test"),
    ("Open the Project Test folder on desktop.", "Unrelated"),
    ("Open the .env folder on desktop.", ".env"),
    ("Open the folder .. on desktop.", ".."),
    ("Open the Project Test folder on desktop.", "C:\\Windows"),
    ("Open Project Test on desktop or downloads.", "Project Test"),
])
def test_recovery_cannot_widen_authority(host, prompt, location):
    folders, shell, _, visits = host
    (folders["desktop"] / "Project_Test").mkdir()
    agent, _, _, _ = make_agent(native("open_folder", location=location))
    agent.respond(prompt)
    shell.assert_not_called()
    assert visits == []


def test_invalid_timestamp_does_not_crash_directory_listing(host, monkeypatch):
    folders, _, _, _ = host
    put(folders["desktop"], "test.txt")
    # An unsupported timestamp should not abort an otherwise safe listing.
    original = discovery.datetime
    fake = Mock(wraps=original)
    fake.fromtimestamp.side_effect = OverflowError
    monkeypatch.setattr(discovery, "datetime", fake)
    agent, _, _, _ = make_agent(native("list_directory", location="desktop"))
    reply = agent.respond("List my desktop files.")
    assert "test.txt" in reply.user_text
    assert agent.last_tool_results[-1].value["items"][0]["modified"] is None


def test_capitalized_known_folder_is_not_a_named_search(host):
    folders, _, _, _ = host
    put(folders["desktop"], "home.txt")
    agent, _, _, _ = make_agent(native("list_directory", location="Desktop"))
    reply = agent.respond("List my Desktop.")
    assert "home.txt" in reply.user_text
    assert [result.name for result in agent.last_tool_results] == ["list_directory"]


def test_named_listing_not_an_unrelated_question(host):
    folders, _, _, visits = host
    (folders["desktop"] / "Project Test").mkdir()
    agent, _, _, _ = make_agent(native("list_directory", location="Project Test"))
    agent.respond("What is Project Test?")
    assert visits == []
