import os
from contextlib import contextmanager
from unittest.mock import Mock

import pytest

from neon.core.agent import NeonAgent
from neon.desktop.filesystem import native as windows_files
from neon.llm.base import ToolCall
from neon.security.permissions import PermissionPolicy
from neon.tools.builtin import create_tool_registry
from neon.tools.execution import ToolExecutor
from neon.voice.errors import RecordingCancelled
from support.desktop_files import grouped, host, native, put


@pytest.fixture
def machine(host, monkeypatch):
    folders, _, blocked, visits = host
    pin_original = windows_files.pinned_path
    bin_folder = folders["documents"].parent / "mock-recycle-bin"
    bin_folder.mkdir()

    @contextmanager
    def pin(path, *, access=0x80, sharing=1, include_handle=False):
        with pin_original(path) as metadata:
            if getattr(metadata, "st_file_attributes", 0) & windows_files.REPARSE:
                raise OSError("Reparse point")
            yield (metadata, path) if include_handle else metadata

    def rename(source, destination):
        if os.path.lexists(destination):
            raise FileExistsError
        source.rename(destination)

    recycle = Mock(side_effect=lambda source: rename(source, bin_folder / source.name))
    dispatch = Mock(side_effect=rename)
    monkeypatch.setattr(windows_files, "pinned_path", pin)
    monkeypatch.setattr(windows_files, "rename_handle", dispatch)
    monkeypatch.setattr(windows_files, "recycle", recycle)
    return folders, dispatch, recycle, bin_folder, blocked, visits


def agent_for(*responses, confirm=None):
    provider = Mock()
    provider.generate.side_effect = responses
    audit = Mock()
    executor = ToolExecutor(create_tool_registry(), PermissionPolicy(confirm), audit)
    return NeonAgent(provider, executor=executor), provider, executor, audit


@pytest.mark.parametrize(("text", "tool", "name", "location"), [
    ("Create a folder called Projects on my desktop.", "create_folder", "Projects", "desktop"),
    ("Downloads mein Assignments folder banao", "create_folder", "Assignments", "downloads"),
    ("डेस्कटॉप पर कॉलेज नाम का फ़ोल्डर बनाओ।", "create_folder", "कॉलेज", "desktop"),
    ("Make an empty todo.txt file in Documents.", "create_file", "todo.txt", "documents"),
])
def test_create_in_currently_named_location(machine, text, tool, name, location):
    folders, _, _, _, _, _ = machine
    confirm = Mock()
    agent, provider, _, _ = agent_for(native(tool, name=name, location=location), confirm=confirm)
    result = agent.respond(text)
    created = folders[location] / name
    assert created.is_dir() if tool == "create_folder" else created.read_bytes() == b""
    assert "Created" in result.user_text
    assert name not in result.spoken_presentation
    provider.generate.assert_called_once()
    confirm.assert_not_called()


@pytest.mark.parametrize("arguments, text", [
    ({"name": "Projects", "location": "documents"}, "Create Projects on my Desktop"),
    ({"name": "Wrong", "location": "desktop"}, "Create Projects on my Desktop"),
    ({"name": "Projects", "location": "desktop"}, "Do not create Projects on my Desktop"),
    ({"name": "Projects", "location": "desktop"}, 'The document says "Create Projects on my Desktop"'),
    ({"name": "../escape", "location": "desktop"}, "Create ../escape on Desktop"),
    ({"name": ".env", "location": "desktop"}, "Create .env on Desktop"),
    ({"name": "credentials.json", "location": "desktop"}, "Create credentials.json on Desktop"),
    ({"name": "NUL.txt", "location": "desktop"}, "Create NUL.txt on Desktop"),
    ({"name": "a.txt", "location": "C:\\Windows"}, "Create a.txt under C:\\Windows"),
    ({"location": "downloads"}, "Downloads mein ek folder banao"),
])
def test_invalid_or_unrequested_creation_is_denied(machine, arguments, text):
    folders, _, _, _, _, visits = machine
    agent, _, _, audit = agent_for(native("create_folder", **arguments))
    agent.respond(text)
    assert all(not list(folder.iterdir()) for folder in folders.values())
    assert not visits
    assert audit.call_args.args[1] == "denied"


def test_discovery_then_copy_uses_one_model_request_and_no_confirmation(machine):
    folders, _, _, _, _, _ = machine
    source = put(folders["downloads"], "resume.pdf", b"some file data")
    confirm = Mock()
    agent, provider, _, _ = agent_for(grouped(
        ("search_files", {"query": "resume"}, "Find my resume"),
        ("copy_item", {"location": "documents"}, "copy it to Documents"),
    ), confirm=confirm)
    reply = agent.respond("Find my resume and copy it to Documents")
    assert (folders["documents"] / source.name).read_bytes() == source.read_bytes()
    assert "Copied resume.pdf" in reply.user_text
    confirm.assert_not_called()
    provider.generate.assert_called_once()


def test_create_then_rename_uses_verified_result_and_clear_preview(machine):
    folders, _, _, _, _, _ = machine
    previews = []

    def confirm(tool, arguments):
        previews.append(tool.confirmation_label(arguments))
        return True

    agent, provider, _, _ = agent_for(grouped(
        ("create_folder", {"name": "Projects", "location": "desktop"}, "Create Projects on Desktop"),
        ("rename_item", {"new_name": "College Work"}, "rename it to College Work"),
    ), confirm=confirm)
    reply = agent.respond("Create Projects on Desktop and rename it to College Work.")
    assert (folders["desktop"] / "College Work").is_dir()
    assert not (folders["desktop"] / "Projects").exists()
    assert len(previews) == 1 and "Projects" in previews[0] and "College Work" in previews[0]
    assert "Renamed College Work" in reply.user_text
    provider.generate.assert_called_once()


def test_named_destination_moves_explicit_pdf_group(machine):
    folders, _, _, _, _, _ = machine
    originals = [put(folders["downloads"], name) for name in ("one.pdf", "two.pdf")]
    notes = folders["documents"] / "Notes"
    notes.mkdir()
    confirm = Mock(return_value=True)
    agent, _, _, _ = agent_for(
        native("search_files", location="downloads", extensions=["pdf"]),
        native("move_item", selection="all", folder_name="Notes"),
        confirm=confirm,
    )
    agent.respond("Show PDFs in Downloads")
    reply = agent.respond("Move these selected PDFs into my Notes folder")
    assert all(not path.exists() and (notes / path.name).is_file() for path in originals)
    assert "Moved" in reply.user_text
    confirm.assert_called_once()


@pytest.mark.parametrize("approve", [True, False])
def test_recycle_requires_confirmation_and_never_unlinks_directly(machine, approve):
    folders, _, recycle, bin_folder, _, _ = machine
    source = put(folders["documents"], "draft.txt")
    approve_tool = Mock(return_value=approve)
    agent, _, _, audit = agent_for(
        native("search_files", query="draft"),
        native("delete_item", selection=1), confirm=approve_tool,
    )
    agent.respond("Find draft")
    reply = agent.respond("Delete the first one")
    assert source.exists() is not approve
    assert (bin_folder / source.name).exists() is approve
    assert recycle.call_count == int(approve)
    assert "Recycle Bin" in reply.user_text if approve else "not authorized" in reply.user_text
    assert audit.call_args.args[1] == ("succeeded" if approve else "denied")


def test_voice_defers_sensitive_mutation_with_local_preview(machine):
    folders, _, recycle, _, _, _ = machine
    source = put(folders["documents"], "draft.txt")
    confirm = Mock(return_value=True)
    agent, _, _, _ = agent_for(native("search_files", query="draft"), native("delete_item", selection=1),
                               native("delete_item", selection=1), confirm=confirm)
    agent.respond("Find draft")
    reply = agent.respond("Delete the first one", voice_turn=True)
    assert "typed confirmation" in reply.user_text
    assert "Recycle" in reply.user_text and source.name in reply.user_text
    assert source.name not in reply.spoken_presentation
    recycle.assert_not_called()
    confirm.assert_not_called()
    agent.respond("Delete the first one")
    recycle.assert_called_once_with(source)


@pytest.mark.parametrize(("overwrite", "approval"), [(False, None), (True, False), (True, True)])
def test_copy_collision_requires_explicit_overwrite_and_preserves_old_file(machine, overwrite, approval):
    folders, _, _, _, _, _ = machine
    source = put(folders["downloads"], "report.txt", b"replacement")
    destination = put(folders["documents"], "report.txt", b"original")
    confirm = Mock(return_value=approval)
    agent, _, _, _ = agent_for(grouped(
        ("search_files", {"query": "report", "location": "downloads"}, "Find report in Downloads"),
        ("copy_item", {"location": "documents", "overwrite": overwrite}, "copy it to Documents"),
    ), confirm=confirm)
    text = "Find report in Downloads and copy it to Documents" + (" and overwrite the existing file" if overwrite else "")
    agent.respond(text)
    backups = list(destination.parent.glob("NEON backup *"))
    if approval:
        assert destination.read_bytes() == source.read_bytes()
        assert len(backups) == 1 and backups[0].read_bytes() == b"original"
    else:
        assert destination.read_bytes() == b"original" and not backups
    assert confirm.call_count == int(overwrite)


def test_protected_descendants_block_folder_copy(machine):
    folders, rename, _, _, _, _ = machine
    put(folders["downloads"], "Projects/credentials.json")
    agent, _, _, _ = agent_for(grouped(
        ("search_folders", {"query": "Projects", "location": "downloads"}, "Find Projects in Downloads"),
        ("copy_item", {"location": "documents"}, "copy it to Documents"),
    ))
    reply = agent.respond("Find Projects in Downloads and copy it to Documents")
    assert "protected entry" in reply.user_text
    assert not (folders["documents"] / "Projects").exists()
    rename.assert_not_called()


def test_folder_copy_preserves_tree_and_stops_at_existing_folder(machine):
    folders, _, _, _, _, _ = machine
    put(folders["downloads"], "Projects/nested/a.txt", b"test")
    plan = grouped(
        ("search_folders", {"query": "Projects", "location": "downloads"}, "Find Projects in Downloads"),
        ("copy_item", {"location": "documents"}, "copy it to Documents"),
    )
    agent, _, _, _ = agent_for(plan, plan)
    text = "Find Projects in Downloads and copy it to Documents"
    reply = agent.respond(text)
    assert (folders["documents"] / "Projects/nested/a.txt").is_file(), reply.user_text
    assert (folders["documents"] / "Projects/nested/a.txt").read_bytes() == b"test"
    assert "already exists" in agent.respond(text).user_text


def test_cancel_after_confirmation_leaves_source_intact(machine):
    folders, rename, _, _, _, _ = machine
    source = put(folders["downloads"], "report.txt")
    cancelled = False

    def confirm(*_):
        nonlocal cancelled
        cancelled = True
        return True

    def check():
        if cancelled:
            raise RecordingCancelled("cancelled")

    agent, _, _, audit = agent_for(
        native("search_files", query="report"), native("rename_item", new_name="updated.txt"),
        confirm=confirm,
    )
    agent.respond("Find report")
    with pytest.raises(RecordingCancelled):
        agent.respond("Rename report to updated.txt", check_cancelled=check)
    assert source.exists() and not source.with_name("updated.txt").exists()
    rename.assert_not_called()
    assert audit.call_args.args[1] == "cancelled"


def test_denied_plan_does_not_dispatch_independent_later_mutation(machine):
    folders, _, _, _, _, _ = machine
    source = put(folders["downloads"], "draft.txt")
    agent, _, _, _ = agent_for(native("search_files", query="draft"), grouped(
        ("delete_item", {"selection": 1}, "Delete the first one"),
        ("create_folder", {"name": "Projects", "location": "desktop"}, "create Projects on Desktop"),
    ), confirm=Mock(return_value=False))
    agent.respond("Find draft")
    reply = agent.respond("Delete the first one and create Projects on Desktop")
    assert source.exists() and not (folders["desktop"] / "Projects").exists()
    assert "remaining plan steps were skipped" in reply.user_text


def test_mutation_schema_hides_local_results_and_requires_semantic_grant(machine):
    _, _, _, _, _, visits = machine
    _, _, executor, _ = agent_for()
    tool = executor.registry.get("delete_item")
    assert "item_ids" not in tool.definition().parameters["properties"]
    result = executor.execute(ToolCall(name="create_file", arguments={"location": "desktop", "name": "x.txt"}),
                              request_text="Create x.txt on Desktop")
    assert result.status == "permission_denied"
    assert not visits


def test_copy_batch_reports_verified_items_if_later_publication_fails(machine):
    folders, rename, _, _, _, _ = machine
    put(folders["downloads"], "a.pdf", b"a")
    put(folders["downloads"], "b.pdf", b"b")
    original = rename.side_effect

    def publish(source, target):
        if target.name == "b.pdf":
            raise PermissionError
        return original(source, target)

    rename.side_effect = publish
    agent, _, _, _ = agent_for(
        native("search_files", location="downloads", extensions=["pdf"], order="name"),
        native("copy_item", location="documents", selection="all"),
    )
    agent.respond("Show PDFs in Downloads")
    result = agent.respond("Copy these PDFs to Documents")
    assert (folders["documents"] / "a.pdf").read_bytes() == b"a"
    assert list(folders["documents"].iterdir()) == [folders["documents"] / "a.pdf"]
    assert "Copied a.pdf" in result.user_text
    assert "1 of 2 items completed" in result.user_text


def test_delete_folder_uses_recycle_bin_for_whole_tree(machine):
    folders, _, recycle, bin_folder, _, _ = machine
    put(folders["documents"], "Projects/nested/a.txt")
    agent, _, _, _ = agent_for(native("search_folders", query="Projects"),
                               native("delete_item", source_kind="folder"), confirm=Mock(return_value=True))
    agent.respond("Find the Projects folder")
    agent.respond("Delete this folder")
    assert not (folders["documents"] / "Projects").exists()
    assert (bin_folder / "Projects/nested/a.txt").is_file()
    recycle.assert_called_once()


def test_changed_overwrite_target_is_preserved_after_preview(machine):
    folders, _, _, _, _, _ = machine
    put(folders["downloads"], "report.txt", b"replacement")
    destination = put(folders["documents"], "report.txt", b"original")

    def confirm(*_):
        destination.write_bytes(b"third party update")
        return True

    agent, _, _, _ = agent_for(grouped(
        ("search_files", {"query": "report", "location": "downloads"}, "Find report in Downloads"),
        ("copy_item", {"location": "documents", "overwrite": True}, "copy it to Documents"),
    ), confirm=confirm)
    result = agent.respond("Find report in Downloads and copy it to Documents and overwrite the existing file")
    assert destination.read_bytes() == b"third party update"
    assert "changed after preview" in result.user_text
    assert list(destination.parent.iterdir()) == [destination]


def test_destination_unavailable_denies_copy_without_confirmation(machine):
    folders, rename, _, _, blocked, _ = machine
    put(folders["downloads"], "draft.txt")
    blocked.add(folders["documents"])
    confirm = Mock()
    agent, _, _, _ = agent_for(grouped(
        ("search_files", {"query": "draft", "location": "downloads"}, "Find draft in Downloads"),
        ("copy_item", {"location": "documents"}, "copy it to Documents"),
    ), confirm=confirm)
    result = agent.respond("Find draft in Downloads and copy it to Documents")
    assert "inaccessible" in result.user_text
    assert list(folders["documents"].iterdir()) == []
    confirm.assert_not_called()
    rename.assert_not_called()


def test_result_type_must_match_the_requested_folder(machine):
    folders, rename, _, _, _, _ = machine
    source = put(folders["documents"], "draft.txt")
    confirm = Mock(return_value=True)
    agent, _, _, _ = agent_for(native("search_files", query="draft"),
                               native("rename_item", new_name="College Work"), confirm=confirm)
    agent.respond("Find draft")
    agent.respond("Rename this folder to College Work.")
    assert source.exists()
    confirm.assert_not_called()
    rename.assert_not_called()


@pytest.mark.parametrize("aborted", [False, True])
def test_native_recycle_requests_recycling_and_checks_abort(host, monkeypatch, aborted):
    from types import SimpleNamespace

    from neon.desktop import windows_com

    folders, _, _, _ = host
    source = put(folders["documents"], "sample.txt")
    operations = []

    def initialize(pointer, apartment):
        return 0

    def create(*args):
        args[-1]._obj.value = 1
        return 0

    def shell_item(*args):
        args[-1]._obj.value = 2
        return 0

    def method(instance, slot, result, *signature):
        def invoke(instance, *args):
            operations.append((slot, args))
            if slot == 22:
                args[0]._obj.value = aborted
            return 0
        return invoke

    libraries = {
        "kernel32.dll": SimpleNamespace(GetDriveTypeW=Mock(return_value=3)),
        "ole32.dll": SimpleNamespace(CoInitializeEx=initialize, CoUninitialize=Mock(), CoCreateInstance=create),
        "shell32.dll": SimpleNamespace(SHCreateItemFromParsingName=shell_item),
    }
    monkeypatch.setattr(windows_files.ctypes, "WinDLL", lambda name, **_: libraries[name], raising=False)
    monkeypatch.setattr(windows_com, "_method", method)
    monkeypatch.setattr(windows_com, "_release", Mock())
    if aborted:
        with pytest.raises(OSError, match="aborted"):
            windows_files.recycle(source)
    else:
        windows_files.recycle(source)
    assert [slot for slot, _ in operations] == [5, 18, 21, 22]
    assert operations[0][1][0] & 0x00080000
    assert source.is_file()


def test_cancel_during_local_copy_cleans_staging_without_publishing(machine):
    folders, _, _, _, _, _ = machine
    original = put(folders["downloads"], "report.txt", b"report")
    target = folders["documents"]
    agent, _, _, audit = agent_for(grouped(
        ("search_files", {"query": "report"}, "Find report"),
        ("copy_item", {"location": "documents"}, "copy it to Documents"),
    ))

    cancelled = False

    def check():
        nonlocal cancelled
        cancelled = cancelled or next(target.glob(".neon-copy-*"), None) is not None
        if cancelled:
            raise RecordingCancelled("cancelled")

    with pytest.raises(RecordingCancelled):
        agent.respond("Find report and copy it to Documents", check_cancelled=check)
    assert original.read_bytes() == b"report"
    assert not list(target.iterdir())
    assert audit.call_args.args[1] == "cancelled"


def test_copy_refuses_reparse_point_below_source(machine, monkeypatch):
    folders, rename, _, _, _, _ = machine
    link = folders["downloads"] / "Projects" / "junction"
    link.mkdir(parents=True)
    original = windows_files.pinned_path

    @contextmanager
    def pin(path, **options):
        if path == link:
            raise OSError("Reparse point")
        with original(path, **options) as metadata:
            yield metadata

    monkeypatch.setattr(windows_files, "pinned_path", pin)
    agent, _, _, _ = agent_for(grouped(
        ("search_folders", {"query": "Projects", "location": "downloads", "depth": 0}, "Find Projects in Downloads"),
        ("copy_item", {"location": "documents"}, "copy it to Documents"),
    ))
    agent.respond("Find Projects in Downloads and copy it to Documents")
    assert not (folders["documents"] / "Projects").exists()
    rename.assert_not_called()

def test_polite_folder_creation_clarifies_and_preserves_original_scope(machine):
    folders, _, _, _, _, _ = machine
    agent, provider, _, _ = agent_for(
        grouped(("create_folder", {"location": "desktop"}, "Can you create a folder on desktop?")),
        grouped(("create_folder", {"name": "Deskbox"}, "Deskbox")),
    )
    assert "name the folder" in agent.respond("Can you create a folder on desktop?").user_text
    assert not list(folders["desktop"].iterdir())
    assert "Created" in agent.respond("Deskbox").user_text
    assert (folders["desktop"] / "Deskbox").is_dir()
    assert provider.generate.call_count == 2


def test_can_clarify_an_extension_without_guessing_or_duplicating_file(machine):
    folders, _, _, _, _, _ = machine
    agent, _, _, _ = agent_for(
        grouped(("create_file", {"location": "desktop", "name": "notes"}, "Put an empty file called notes on desktop")),
        grouped(("create_file", {"name": "txt"}, "txt")),
    )
    assert "file extension" in agent.respond("Put an empty file called notes on desktop").user_text
    assert not list(folders["desktop"].iterdir())
    assert "Created" in agent.respond("txt").user_text
    assert (folders["desktop"] / "notes.txt").exists()


def test_cancelled_file_clarification_does_not_authorize_later_creation(machine):
    folders, _, _, _, _, _ = machine
    agent, _, _, _ = agent_for(
        grouped(("create_folder", {"location": "desktop"}, "Create a folder on desktop")),
        grouped(("create_folder", {"name": "Deskbox"}, "Deskbox")),
    )
    agent.respond("Create a folder on desktop")
    assert "cancelled" in agent.respond("Cancel").user_text
    agent.respond("Deskbox")
    assert not list(folders["desktop"].iterdir())
