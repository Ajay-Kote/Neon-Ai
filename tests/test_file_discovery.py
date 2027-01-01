import os
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from neon.core.config import Settings
from neon.desktop.filesystem import discovery as files
from neon.desktop.filesystem import native as windows_files
from neon.llm.base import LLMResponse, ToolCall
from neon.voice.errors import RecordingCancelled
from support.desktop_files import grouped, host, make_agent, native, put


@pytest.mark.parametrize(("prompt", "name", "arguments"), [
    ("Find my resume.", "search_files", {"query": "resume"}),
    ("Desktop pe jo PDF hai woh dikhao.", "search_files", {"location": "desktop", "extensions": ["pdf"]}),
    ("Where is my project folder?", "search_folders", {"query": "project"}),
    ("डाउनलोड में PDF दिखाओ।", "search_files", {"location": "downloads", "extensions": ["pdf"]}),
])
def test_semantic_discovery_stays_local(host, prompt, name, arguments):
    folders, shell, _, _ = host
    put(folders["desktop"], "resume - निजी.pdf")
    put(folders["downloads"], "resume - निजी.pdf")
    (folders["documents"] / "project-Nāgarī").mkdir()
    agent, provider, _, _ = make_agent(native(name, **arguments), LLMResponse(text="Hello."))
    reply = agent.respond(prompt, voice_turn=True)
    expected = "project-Nāgarī" if name == "search_folders" else "resume - निजी.pdf"
    assert expected in reply.user_text
    assert expected not in reply.spoken_presentation
    assert str(folders["desktop"]) not in reply.user_text
    agent.respond("Hello")
    later_request = provider.generate.call_args.args[0]
    assert all(expected not in message.text for message in later_request.messages)
    assert not later_request.tool_exchanges
    shell.assert_not_called()


def test_rank_filters_size_dates_and_extension(host):
    folders, _, _, _ = host
    yesterday = date.today() - timedelta(days=1)
    folder = folders["downloads"]
    put(folder, "Java.java", b"x" * 20, modified=yesterday)
    put(folder, "Java helper.java", b"x" * 30, modified=yesterday)
    put(folder, "Old Java.java", b"x" * 20, modified=yesterday - timedelta(days=1))
    put(folder, "Small Java.java", b"x", modified=yesterday)
    put(folder, "Java.txt", b"x" * 20, modified=yesterday)
    agent, provider, _, _ = make_agent(native(
        "search_files", location="downloads", query="Java", extensions=["JAVA"], file_type="code",
        min_bytes=10, max_bytes=35, modified_after=str(yesterday), modified_before=str(date.today()),
    ))
    reply = agent.respond("Find Java files in Downloads modified yesterday, between 10 and 35 bytes")
    rows = agent.last_tool_results[0].value["items"]
    assert [row["name"] for row in rows] == ["Java.java", "Java helper.java"]
    assert "yesterday was " + str(yesterday) in provider.generate.call_args.args[0].system_instruction
    assert "Java helper.java" in reply.user_text


def test_pagination_and_bounded_inaccessible_scope(host, monkeypatch):
    folders, _, inaccessible, visits = host
    put(folders["downloads"], "a.txt")
    put(folders["downloads"], "b.txt")
    put(folders["downloads"], "c.txt")
    blocked = folders["downloads"] / "blocked"
    blocked.mkdir()
    inaccessible.add(blocked)
    agent, _, executor, _ = make_agent(native("search_files", location="downloads", limit=1, offset=1, order="name"))
    agent.respond("Show page two of Downloads files")
    data = agent.last_tool_results[0].value
    assert [row["name"] for row in data["items"]] == ["b.txt"]
    assert data["next_offset"] == 2 and data["incomplete"]
    assert blocked in visits
    limited, _, _, _ = make_agent(native("search_files", location="downloads"), entries=1)
    limited.respond("Search Downloads files")
    bounded = limited.last_tool_results[0].value
    assert bounded["incomplete"] and len(bounded["items"]) <= 1
    from neon.desktop import capabilities, platform
    ready = platform.Probe("available", "fixture")
    monkeypatch.setattr(capabilities, "detect_platform", lambda: platform.PlatformReport(
        "win32", True, 26100, ready, ready, {}, {},
    ))
    capability = executor.execute(ToolCall(name="get_desktop_capabilities")).value
    assert capability["capabilities"]["file_discovery"]["status"] == "implemented_available"


def test_duplicate_names_clarify_then_select_second_locally(host):
    folders, shell, _, _ = host
    yesterday = date.today() - timedelta(days=1)
    older = put(folders["documents"], "resume.pdf", modified=yesterday)
    put(folders["downloads"], "resume.pdf")
    agent, provider, _, audit = make_agent(
        grouped(
            ("search_files", {"query": "resume"}, "Find my resume"),
            ("open_file", {}, "open it"),
        ),
        native("open_file", selection=2),
        native("get_file_info"),
    )
    first = agent.respond("Find my resume and open it")
    assert "documents / resume.pdf" in first.user_text and "downloads / resume.pdf" in first.user_text
    shell.assert_not_called()
    second = agent.respond("Open the second one")
    shell.assert_called_once_with(older, False)
    assert "could not be verified" in second.user_text
    assert agent.last_tool_results[-1].status == "unverified"
    details = agent.respond("Show its details")
    assert "4 bytes" in details.user_text
    request = provider.generate.call_args_list[1].args[0]
    assert "resume.pdf" not in repr(request.model_dump()) and "fs_" not in repr(request.model_dump())
    assert "resume" not in repr(audit.call_args_list)


def test_newest_file_resolves_locally_in_one_model_request(host):
    folders, shell, _, _ = host
    put(folders["desktop"], "resume.pdf", modified=date.today() - timedelta(days=10))
    latest = put(folders["documents"], "resume 2026.pdf")
    agent, provider, _, _ = make_agent(grouped(
        ("search_files", {"query": "resume", "order": "relevance", "limit": 1}, "latest resume"),
        ("open_file", {"selection": "newest"}, "Open my latest resume"),
    ))
    agent.respond("Open my latest resume")
    provider.generate.assert_called_once()
    shell.assert_called_once_with(latest, False)


def test_open_downloads_and_list_results_in_one_plan(host):
    folders, shell, _, _ = host
    put(folders["downloads"], "notes.txt")
    agent, provider, _, _ = make_agent(grouped(
        ("open_folder", {"location": "downloads"}, "Show my Downloads folder"),
        ("list_directory", {"location": "downloads"}, "list its files"),
    ))
    reply = agent.respond("Show my Downloads folder and list its files")
    shell.assert_called_once_with(folders["downloads"], True)
    assert "notes.txt" in reply.user_text
    provider.generate.assert_called_once()


@pytest.mark.parametrize("suffix, content", [
    (".exe", b"MZ"), (".ps1", b"echo"), (".msi", b"data"), (".cmd", b"data"),
    (".pdf", b"MZsmuggled"), (".txt", b"#!bad script"), (".pdf", b"PK\x03\x04"),
])
def test_never_shell_opens_executable_scripts_or_disguised_binary(host, suffix, content):
    folders, shell, _, _ = host
    put(folders["documents"], "sample" + suffix, content)
    agent, _, _, _ = make_agent(grouped(
        ("search_files", {"query": "sample"}, "Find sample"),
        ("open_file", {}, "open it"),
    ))
    reply = agent.respond("Find sample and open it")
    assert "allowlist" in reply.user_text or "signature" in reply.user_text
    shell.assert_not_called()


@pytest.mark.parametrize("path", [r"C:\Windows", r"C:\Users\Test\.ssh", r"C:\thing\..\thing",
                                   r"C:\thing:stream", r"\\server\share", r"\\?\C:\test", r"C:\test\NUL.txt"])
def test_unsafe_locations_fail_preflight(host, path):
    _, shell, _, visits = host
    agent, _, _, audit = make_agent(native("list_directory", location=path))
    agent.respond("List " + path)
    assert not visits
    shell.assert_not_called()
    assert audit.call_args_list[-1].args[1] == "denied"


@pytest.mark.skipif(os.name != "nt", reason="Fixture requires a real Windows drive-letter path.")
def test_unmentioned_custom_directory_denied_even_without_request(host):
    folders, _, _, visits = host
    location = str(folders["desktop"])
    _, _, executor, _ = make_agent()
    forged = executor.execute(ToolCall(name="list_directory", arguments={"location": location}))
    assert forged.status == "permission_denied"
    assert not visits
    approved = executor.execute(ToolCall(name="list_directory", arguments={"location": location}),
                                request_text=f'List "{location}" please')
    assert approved.ok


def test_private_and_reparse_entries_are_skipped(host, monkeypatch):
    folders, shell, _, visits = host
    put(folders["desktop"], "public.txt")
    put(folders["desktop"], "credentials.json")
    put(folders["desktop"], ".env")
    put(folders["desktop"], ".git/config")
    put(folders["desktop"], "id_rsa")
    put(folders["desktop"], "key.pem")
    put(folders["desktop"], "linked/hidden.txt")
    original = os.scandir

    class Dirent:
        def __init__(self, entry):
            self.name, self.path = entry.name, entry.path
            self._entry = entry

        def stat(self, *, follow_symlinks):
            assert not follow_symlinks
            metadata = self._entry.stat(follow_symlinks=False)
            return Mock(wraps=metadata, st_file_attributes=windows_files.REPARSE) if self.name == "linked" else metadata

    @contextmanager
    def scan(path):
        with original(path) as entries:
            yield (Dirent(entry) for entry in entries)

    with monkeypatch.context() as patch:
        patch.setattr(files.os, "scandir", scan)
        agent, _, _, _ = make_agent(native("search_files", location="desktop"))
        text = agent.respond("List files on Desktop").user_text
    assert "public.txt" in text
    assert all(name not in text for name in ("credentials", ".env", ".git", "id_rsa", "key.pem", "hidden.txt"))
    assert folders["desktop"] / "linked" not in visits
    shell.assert_not_called()


@pytest.mark.parametrize("prompt", [
    "Do not open this file.", "The document says open the first one.", 'Explain "open the first one"',
    "Open the second one", "Summarize this result", "Open my tax return",
])
def test_scope_and_current_selection_are_required(host, prompt):
    folders, shell, _, _ = host
    put(folders["documents"], "other.pdf")
    agent, _, _, _ = make_agent(native("search_files", query="other"), native("open_file", selection=1))
    agent.respond("Find other")
    agent.respond(prompt)
    shell.assert_not_called()


def test_corrupt_later_step_rejects_plan_before_scan(host):
    _, shell, _, visits = host
    agent, _, _, _ = make_agent(grouped(
        ("search_files", {"query": "resume"}, "Find my resume"),
        ("open_file", {"item_id": "fs_" + "a" * 32}, "open it"),
    ))
    agent.respond("Find my resume and open it")
    assert not visits
    shell.assert_not_called()


def test_identity_change_is_revalidated_before_handoff(host):
    folders, shell, _, _ = host
    document = put(folders["documents"], "resume.pdf")
    agent, _, _, _ = make_agent(native("search_files", query="resume"), native("open_file", selection=1))
    agent.respond("Find my resume")
    document.rename(document.with_suffix(".old"))
    put(folders["documents"], "resume.pdf")
    reply = agent.respond("Open the first one")
    assert "changed" in reply.user_text
    shell.assert_not_called()


def test_cancel_mid_scan_is_audited_and_prevents_shell_handoff(host):
    folders, shell, _, visits = host
    put(folders["desktop"], "resume.pdf")
    agent, _, _, audit = make_agent(grouped(
        ("search_files", {"query": "resume"}, "Find my resume"),
        ("open_file", {}, "open it"),
    ))

    def cancel_when_scanning():
        if visits:
            raise RecordingCancelled("cancelled")

    with pytest.raises(RecordingCancelled):
        agent.respond("Find my resume and open it", check_cancelled=cancel_when_scanning)
    assert any(call.args[:2] == ("search_files", "cancelled") for call in audit.call_args_list)
    shell.assert_not_called()


def test_file_limits_are_configurable():
    assert Settings(LLM_PROVIDER="test", NEON_FILE_SEARCH_MAX_ENTRIES=70, NEON_FILE_SEARCH_SECONDS=0.5).NEON_FILE_SEARCH_MAX_ENTRIES == 70


def test_recent_files_and_followup_next_page_reuse_local_filters(host):
    folders, _, _, _ = host
    directory = folders["downloads"]
    recent = date.today()
    put(directory, "new.pdf", modified=recent)
    put(directory, "yesterday.pdf", modified=recent - timedelta(days=1))
    put(directory, "older.pdf", modified=recent - timedelta(days=20))
    put(directory, "different.txt", modified=recent)
    agent, provider, _, _ = make_agent(
        native("get_recent_files", location="downloads", extensions=["pdf"], limit=1),
        native("get_recent_files", next_page=True),
    )
    first = agent.respond("Show recent PDFs in Downloads")
    assert "new.pdf" in first.user_text and "older.pdf" not in first.user_text
    second = agent.respond("Show the next page")
    assert "yesterday.pdf" in second.user_text and "different.txt" not in second.user_text
    request = provider.generate.call_args.args[0]
    assert "next_page=true" in request.system_instruction
    assert all("new.pdf" not in message.text for message in request.messages)


def test_lists_local_drives_without_scanning_them(host):
    folders, _, _, visits = host
    agent, _, _, _ = make_agent(native("list_directory", location="drives"))
    reply = agent.respond("What drives are available?")
    root = Path(folders["downloads"].anchor)
    assert root.anchor in reply.user_text
    assert visits == [root]


@pytest.mark.skipif(os.name != "nt", reason="Fixture requires a real Windows drive-letter path.")
def test_open_folder_allows_a_quoted_literal_path(host):
    folders, shell, _, _ = host
    destination = folders["downloads"] / "two words"
    destination.mkdir()
    agent, _, _, _ = make_agent(native("open_folder", location=str(destination)))
    agent.respond(f'Open folder "{destination}" please')
    shell.assert_called_once_with(destination, True)


@pytest.mark.skipif(os.name != "nt", reason="Fixture requires a real Windows drive-letter path.")
def test_open_folder_deduplicates_known_folder_and_explicit_path(host):
    folders, shell, _, _ = host
    destination = folders["downloads"]
    agent, _, _, audit = make_agent(grouped(
        ("open_folder", {"location": "downloads"}, "Open Downloads"),
        ("open_folder", {"location": str(destination)}, f"open {destination}"),
    ))
    agent.respond(f"Open Downloads and open {destination}")
    shell.assert_called_once_with(destination, True)
    assert any(call.args[:2] == ("open_folder", "duplicate") for call in audit.call_args_list)


def test_newest_tie_does_not_open_either_result(host):
    folders, shell, _, _ = host
    today = date.today()
    put(folders["documents"], "a.pdf", modified=today)
    put(folders["documents"], "b.pdf", modified=today)
    agent, _, _, _ = make_agent(grouped(
        ("search_files", {"extensions": ["pdf"], "location": "documents"}, "PDFs in Documents"),
        ("open_file", {"selection": "newest"}, "open the newest one"),
    ))
    reply = agent.respond("Find PDFs in Documents and open the newest one")
    shell.assert_not_called()
    assert "Which result" in reply.user_text


def test_hindi_open_follows_local_ordinal(host):
    folders, shell, _, _ = host
    put(folders["desktop"], "a.pdf")
    target = put(folders["desktop"], "b.pdf")
    agent, _, _, _ = make_agent(
        native("search_files", location="desktop", extensions=["pdf"], order="name"),
        native("open_file", selection=2),
    )
    agent.respond("Desktop ke PDF dikhao")
    agent.respond("दूसरी फ़ाइल खोलो।", voice_turn=True)
    shell.assert_called_once_with(target, False)


def test_partial_search_does_not_open_an_apparently_unique_match(host):
    folders, shell, inaccessible, _ = host
    put(folders["documents"], "resume.pdf")
    inaccessible.add(folders["downloads"])
    agent, _, _, _ = make_agent(grouped(
        ("search_files", {"query": "resume"}, "Find my resume"),
        ("open_file", {}, "open it"),
    ))
    reply = agent.respond("Find my resume and open it")
    assert "coverage was limited" in reply.user_text
    assert "Which result" in reply.user_text
    shell.assert_not_called()


def test_multiaction_preflight_rejects_search_scope_mismatch(host):
    folders, shell, _, visits = host
    put(folders["downloads"], "notes.txt")
    agent, _, _, _ = make_agent(grouped(
        ("open_folder", {"location": "downloads"}, "Open Downloads"),
        ("list_directory", {"location": "documents"}, "list its files"),
    ))
    agent.respond("Open Downloads and list its files")
    shell.assert_not_called()
    assert not visits


def test_latest_named_file_cannot_open_without_a_grounded_search_target(host):
    folders, shell, _, visits = host
    put(folders["documents"], "unrelated.pdf")
    agent, _, _, _ = make_agent(grouped(
        ("get_recent_files", {}, "latest resume"),
        ("open_file", {"selection": "newest"}, "Open my latest resume"),
    ))
    agent.respond("Open my latest resume")
    assert not visits
    shell.assert_not_called()


def test_named_latest_request_does_not_reuse_unrelated_previous_page(host):
    folders, shell, _, _ = host
    put(folders["documents"], "unrelated.pdf")
    agent, _, _, _ = make_agent(
        native("get_recent_files"),
        native("open_file", selection="newest"),
    )
    agent.respond("Show recent files")
    agent.respond("Open my latest resume")
    shell.assert_not_called()

@pytest.mark.parametrize("legacy_scope", [False, True])
def test_polite_named_enclosing_folder_is_scoped_locally(host, legacy_scope):
    folders, _, _, _ = host
    (folders["downloads"] / "Neon" / "Deskbox").mkdir(parents=True)
    (folders["desktop"] / "Deskbox").mkdir()
    args = {"query": "Deskbox", **({"location": "Neon"} if legacy_scope else {"scope_folder": "Neon"})}
    agent, provider, _, _ = make_agent(native("search_folders", **args))
    result = agent.respond("Can you find Deskbox folder in Neon folder?")
    assert "1 local match." in result.user_text
    assert "Neon / Deskbox" in result.user_text
    provider.generate.assert_called_once()


def test_leading_location_scopes_named_open(host):
    folders, shell, _, _ = host
    resume = put(folders["desktop"], "Ajay_Kote_Resume.pdf")
    put(folders["documents"], "Ajay_Kote_Resume.pdf")
    prompt = "From desktop, open Ajay Kote Resume."
    agent, provider, _, _ = make_agent(grouped(
        ("search_files", {"location": "desktop", "query": "Ajay Kote Resume"}, "From desktop, open Ajay Kote Resume"),
        ("open_file", {}, "open Ajay Kote Resume"),
    ))
    assert "Opening could not be verified" in agent.respond(prompt).user_text
    shell.assert_called_once_with(resume, False)
    provider.generate.assert_called_once()


def test_legacy_can_you_open_it_binds_previous_folder(host):
    folders, shell, _, _ = host
    path = folders["desktop"] / "Deskbox"
    path.mkdir()
    agent, _, _, _ = make_agent(native("search_folders", query="Deskbox"), native("open_application"))
    agent.respond("Find Deskbox")
    agent.respond("Can you open it?")
    shell.assert_called_once_with(path, True)


def test_spoken_filename_location_and_metadata_followup_stay_local(host):
    folders, shell, _, _ = host
    put(folders["downloads"], "signed_resume.pdf")
    doc = put(folders["documents"], "signed_resume.pdf")
    agent, provider, _, _ = make_agent(
        native("search_files", query="resume"),
        LLMResponse(text="Of course."),
        native("get_file_info"),
        grouped(("open_file", {}, "Bring up the one from Documents")),
    )
    agent.respond("Find my resume")
    assert agent.respond("Thanks").user_text == "Of course."
    reply = agent.respond("Where is signed resume dot PDF in Documents?")
    assert "documents / signed_resume.pdf" in reply.user_text
    agent.respond("Bring up the one from Documents")
    shell.assert_called_once_with(doc, False)
    assert all("signed_resume.pdf" not in msg.text for msg in provider.generate.call_args.args[0].messages)


def test_ambiguous_open_can_be_completed_by_ordinal_without_search_replay(host):
    folders, shell, _, visits = host
    put(folders["desktop"], "resume-old.pdf")
    put(folders["desktop"], "resume-new.pdf")
    agent, _, _, _ = make_agent(
        grouped(("search_files", {"query": "resume"}, "Open my resume"),
                ("open_file", {}, "Open my resume")),
        grouped(("open_file", {"selection": 2}, "The second one")),
    )
    initial = agent.respond("Open my resume")
    assert "Which result" in initial.user_text
    shell.assert_not_called()
    before = len(visits)
    agent.respond("The second one")
    shell.assert_called_once()
    assert len(visits) == before + 1


def test_bad_enclosing_folder_scope_does_not_broaden_search(host):
    folders, _, _, visits = host
    (folders["desktop"] / "Deskbox").mkdir()
    agent, _, _, _ = make_agent(native("search_folders", query="Deskbox", scope_folder="Invented"))
    response = agent.respond("Look for Deskbox inside Neon")
    assert "verify" not in response.user_text
    assert visits == []

def test_typed_provider_failure_before_planning_leaves_no_file_actions(host):
    from neon.llm.base import ProviderError

    _, shell, _, visits = host
    agent, provider, _, _ = make_agent(ProviderError("Gemini is temporarily overloaded.", "overload"))
    with pytest.raises(ProviderError, match="No desktop actions ran"):
        agent.respond("From desktop, open the annual report")
    shell.assert_not_called()
    assert not visits
    provider.generate.assert_called_once()


def test_normal_conversation_does_not_need_action_authorization(host):
    _, shell, _, visits = host
    agent, provider, _, _ = make_agent(LLMResponse(text="Directories are containers for files."))
    assert agent.respond("Can you explain the difference between directories and files?").user_text == (
        "Directories are containers for files."
    )
    assert not visits
    shell.assert_not_called()
    provider.generate.assert_called_once()

def test_missing_open_target_requests_clarification_then_opens_named_match(host):
    folders, shell, _, _ = host
    report = put(folders["desktop"], "annual report.pdf")
    agent, model, _, _ = make_agent(
        native("open_application"),
        grouped(("search_files", {"query": "annual report"}, "annual report"),
                ("open_file", {}, "annual report")),
    )
    assert "Which file or folder" in agent.respond("Can you open it?").user_text
    shell.assert_not_called()
    agent.respond("annual report")
    shell.assert_called_once_with(report, False)
    assert "awaiting the target" in model.generate.call_args.args[0].system_instruction

def test_bare_filename_cannot_authorize_open_without_pending_clarification(host):
    folders, shell, _, visits = host
    put(folders["desktop"], "annual report.pdf")
    agent, _, _, _ = make_agent(grouped(
        ("search_files", {"query": "annual report"}, "annual report"),
        ("open_file", {}, "annual report"),
    ))
    agent.respond("annual report")
    shell.assert_not_called()
    assert not visits
