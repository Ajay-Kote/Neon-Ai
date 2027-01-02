"""Offline qualification of the controlled synthetic download and open gates."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from threading import Event
from unittest.mock import Mock
import os
import socket
import subprocess

import pytest

import main
from neon.core.config import Settings
from neon.research import download_practice as d
from neon.research.cli import ResearchCommands
from neon.research.contracts import ResearchError, canonical_url
from neon.research.session import ResearchSession
from neon.tools.execution import ToolExecutionCancelled


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    # The production code selects a private random directory inside OS temp.
    # Redirect the OS temp parent for deterministic cleanup in these tests.
    monkeypatch.setattr(d.tempfile, "tempdir", str(tmp_path))
    fixture, store, tick = d.DownloadFixture(), d.PracticeStore(), [0.]
    service = d.DownloadPracticeSession(fixture, store, lambda: tick[0])
    yield service, fixture, store, tick
    service.clear()


def test_list_is_metadata_only_no_directory_or_fetch(scenario):
    service, fixture, store, _ = scenario
    fixture.fetch = Mock(wraps=fixture.fetch)
    assert [a.key for a in service.assets()] == ["notes", "table"]
    assert store.root is None
    fixture.fetch.assert_not_called()
    for asset in service.assets():
        with pytest.raises(ResearchError):
            canonical_url(asset.url)


@pytest.mark.parametrize("key", ["notes", "table"])
def test_preview_save_open_cleanup(scenario, key):
    service, fixture, store, _ = scenario
    fixture.fetch = Mock(wraps=fixture.fetch)
    p = service.stage(key)
    path = Path(p.destination.path)
    assert p.asset == fixture.inspect(key)
    assert path.parent == store.root and path.name == p.asset.filename
    assert p.expires == 90 and not path.exists()
    fixture.fetch.assert_not_called()
    with pytest.raises(d.DownloadPracticeError):
        service.plan_open(key)
    result = service.apply(p.confirmation)
    assert result.state == "saved" and result.receipt == store.receipt(p.operation_id)
    assert path.read_bytes() == d._ASSETS[key][2]
    assert sha256(path.read_bytes()).hexdigest() == p.asset.digest
    assert list(store.root.iterdir()) == [path]  # no staging remnants
    fixture.fetch.assert_called_once_with(p.asset)
    with pytest.raises(d.DownloadPracticeError):
        service.apply(p.confirmation)
    with pytest.raises(d.DownloadPracticeError, match="already attempted"):
        service.stage(key)
    with pytest.raises(d.DownloadPracticeError):
        service.open(p.confirmation)
    preview = service.plan_open(key)
    assert preview.receipt == result.receipt and preview.confirmation != p.confirmation
    assert service.open(preview.confirmation) == d._ASSETS[key][2].decode("ascii")
    with pytest.raises(d.DownloadPracticeError):
        service.open(preview.confirmation)
    root = store.root
    assert service.clear()
    assert not root.exists()


@pytest.mark.parametrize("key", [
    "", None, [], "Notes", "notes ", "file.exe", "../notes", "../../outside", "/tmp/notes",
    "C:\\Windows\\file.txt", "notes:stream", "CON", "notes\n", "https://example.com/download",
])
def test_only_catalog_asset(scenario, key):
    service, fixture, store, _ = scenario
    fixture.fetch = Mock()
    with pytest.raises(d.DownloadPracticeError):
        service.stage(key)
    assert store.root is None
    fixture.fetch.assert_not_called()


@pytest.mark.parametrize("attr,value", [
    ("url", "https://evil.example/files/practice-notes.txt"),
    ("url", d.ORIGIN + "/other"),
    ("filename", "../evil.txt"),
    ("filename", "C:\\Windows\\evil.txt"),
    ("filename", "notes.txt:stream"),
    ("filename", "CON"),
    ("filename", "evil.exe"),
    ("filename", "practice-notes.txt."),
    ("mime", "text/html"),
    ("mime", "application/octet-stream"),
    ("length", -1),
    ("length", 999999),
    ("digest", "0"*64),
    ("scope", "bad"),
    ("revision", 0),
    ("revision", True),
    ("key", "table"),
])
def test_untrusted_metadata_rejected(scenario, attr, value):
    service, fixture, store, _ = scenario
    original = fixture.inspect("notes")
    fixture.inspect = Mock(return_value=replace(original, **{attr: value}))
    with pytest.raises(d.DownloadPracticeError):
        service.stage("notes")
    assert store.root is None


@pytest.mark.parametrize("change", [
    {"status": 301}, {"status": 302}, {"status": 307}, {"status": 308},
    {"status": 404}, {"status": 206}, {"status": "200"},
    {"url": "https://evil.example/notes.txt"}, {"url": d.ORIGIN + "/redirect"},
    {"mime": "text/html"}, {"mime": "application/x-msdownload"},
    {"mime": "text/plain; charset=unknown"},
    {"length": -1}, {"length": 0}, {"length": True}, {"length": "53"}, {"length": d.MAX_BYTES + 1},
    {"disposition": "inline"}, {"disposition": 'attachment; filename="../evil.txt"'},
    {"disposition": 'attachment; filename="notes.exe"'},
    {"disposition": 'attachment; filename="practice-notes.txt"; filename*=UTF-8\'\'evil'},
    {"encoding": "gzip"}, {"encoding": "chunked"},
    {"body": b"x"}, {"body": b"x"*53}, {"body": b"\xff"*53},
    {"body": b"a"*(d.MAX_BYTES+1)}, {"body": "not-bytes"},
])
def test_response_rejected_before_storage(scenario, change):
    service, fixture, store, _ = scenario
    p = service.stage("notes")
    original = fixture.fetch(p.asset)
    fixture.fetch = Mock(return_value=replace(original, **change))
    store.publish = Mock(wraps=store.publish)
    with pytest.raises(d.DownloadPracticeError):
        service.apply(p.confirmation)
    assert not Path(p.destination.path).exists()
    assert not list(store.root.iterdir())
    store.publish.assert_not_called()
    assert service.status().state == "rejected"
    with pytest.raises(d.DownloadPracticeError):
        service.stage("notes")
    fixture.fetch.assert_called_once_with(p.asset)


@pytest.mark.parametrize("mode", ["wrong", "wrong-type", "expired", "discard", "clear", "changed-source"])
def test_no_save_without_fresh_exact_approval(scenario, mode):
    service, fixture, store, tick = scenario
    p = service.stage("notes")
    fixture.fetch = Mock(wraps=fixture.fetch)
    if mode in {"wrong", "wrong-type"}:
        with pytest.raises(d.DownloadPracticeError):
            service.apply("SAVE wrong" if mode == "wrong" else [p.confirmation])
    elif mode == "expired":
        tick[0] = 90
    elif mode == "discard":
        service.discard()
    elif mode == "clear":
        service.clear()
    else:
        fixture.revision += 1
    with pytest.raises(d.DownloadPracticeError):
        service.apply(p.confirmation)
    fixture.fetch.assert_not_called()
    assert not Path(p.destination.path).exists()


@pytest.mark.parametrize("attr,value", [
    ("operation_id", "f"*32), ("expires", 1000), ("expires", "forever"),
    ("confirmation", "SAVE wrong"),
])
def test_tampered_save_preview_rejected(scenario, attr, value):
    service, fixture, _, _ = scenario
    p = service.stage("notes")
    fixture.fetch = Mock()
    object.__setattr__(p, attr, value)
    with pytest.raises(d.DownloadPracticeError):
        service.apply(p.confirmation)
    fixture.fetch.assert_not_called()


@pytest.mark.parametrize("attr,value", [
    ("filename", "../outside.txt"), ("filename", "CON"), ("filename", "notes.txt:stream"),
    ("path", "/tmp/evil.txt"), ("root", "/tmp"), ("root_identity", (0,0))
])
def test_tampered_destination_rejected(scenario, attr, value):
    service, fixture, _, _ = scenario
    p = service.stage("notes")
    fixture.fetch = Mock()
    object.__setattr__(p, "destination", replace(p.destination, **{attr: value}))
    with pytest.raises(d.DownloadPracticeError):
        service.apply(p.confirmation)
    fixture.fetch.assert_not_called()


@pytest.mark.parametrize("mode", ["before-stage", "after-stage", "directory", "symlink"])
def test_existing_destination_is_never_overwritten(scenario, tmp_path, mode):
    service, fixture, store, _ = scenario
    filename = fixture.inspect("notes").filename
    dest = Path(store.destination(filename).path)
    if mode == "after-stage":
        p = service.stage("notes")
    if mode == "directory":
        dest.mkdir()
    elif mode == "symlink":
        target = tmp_path / "outside.txt"
        target.write_bytes(b"preserve")
        try:
            dest.symlink_to(target)
        except (OSError, NotImplementedError):
            pytest.skip("symlink privilege unavailable")
    else:
        dest.write_bytes(b"preserve")
    fixture.fetch = Mock(wraps=fixture.fetch)
    with pytest.raises(d.DownloadPracticeError, match="Overwrite"):
        service.apply(p.confirmation) if mode == "after-stage" else service.stage("notes")
    fixture.fetch.assert_not_called()
    if mode != "directory":
        assert dest.read_bytes() == b"preserve"
    else:
        assert dest.is_dir()
    assert not service.clear()
    assert dest.exists()


def test_collision_at_publication_never_overwrites(scenario, monkeypatch):
    service, fixture, store, _ = scenario
    p = service.stage("notes")
    path = Path(p.destination.path)
    original = store._link
    def race(temp, name, fd):
        path.write_bytes(b"existing")
        return original(temp, name, fd)
    monkeypatch.setattr(store, "_link", race)
    result = service.apply(p.confirmation)
    assert result.state == "uncertain"
    assert path.read_bytes() == b"existing"
    assert list(store.root.iterdir()) == [path]
    assert service.reconcile().state == "uncertain"
    assert not service.clear() and path.read_bytes() == b"existing"


def test_root_replaced_after_preview_blocks_save(scenario):
    service, fixture, store, _ = scenario
    p = service.stage("notes")
    root = store.root
    renamed = root.with_name(root.name + "-renamed")
    root.rename(renamed)
    root.mkdir()
    fixture.fetch = Mock()
    with pytest.raises(d.DownloadPracticeError):
        service.apply(p.confirmation)
    fixture.fetch.assert_not_called()
    assert not list(root.iterdir())
    assert not service.clear()


@pytest.mark.parametrize("mode", ["changed", "replaced", "deleted", "hardlink"])
def test_modified_file_not_opened_or_removed(scenario, tmp_path, mode):
    service, _, store, _ = scenario
    p = service.stage("notes")
    assert service.apply(p.confirmation).state == "saved"
    path = Path(p.destination.path)
    preview = service.plan_open("notes")
    if mode == "changed":
        path.write_bytes(b"X"*p.asset.length)
    elif mode == "replaced":
        original = path.with_name("original.txt")
        path.rename(original)
        path.write_bytes(d._ASSETS["notes"][2])
    elif mode == "deleted":
        path.unlink()
    else:
        os.link(path, tmp_path / "outside-hardlink.txt")
    with pytest.raises(d.DownloadPracticeError):
        service.open(preview.confirmation)
    with pytest.raises(d.DownloadPracticeError):
        service.open(preview.confirmation)
    assert not service.clear()
    if mode != "deleted":
        assert path.exists()


@pytest.mark.parametrize("mode", ["wrong", "expired", "discard", "reset", "save-challenge", "tamper"])
def test_open_requires_independent_fresh_confirmation(scenario, mode):
    service, _, store, tick = scenario
    p = service.stage("notes")
    assert service.apply(p.confirmation).state == "saved"
    opened = service.plan_open("notes")
    store.read_verified = Mock(wraps=store.read_verified)
    if mode == "wrong":
        with pytest.raises(d.DownloadPracticeError):
            service.open("OPEN wrong")
    elif mode == "expired":
        tick[0] = 90
    elif mode == "discard":
        service.discard()
    elif mode == "reset":
        service.clear()
    elif mode == "save-challenge":
        with pytest.raises(d.DownloadPracticeError):
            service.open(p.confirmation)
    else:
        object.__setattr__(opened, "expires", 1000)
    with pytest.raises(d.DownloadPracticeError):
        service.open(opened.confirmation)
    store.read_verified.assert_not_called()


@pytest.mark.parametrize("mode", ["timeout-before", "timeout-after", "wrong-receipt", "wrong-source", "cancel-after"])
def test_uncertain_save_only_reconcile_receipt(scenario, mode):
    service, _, store, _ = scenario
    p = service.stage("notes")
    original = store.publish
    def dispatch(preview, data):
        if mode == "timeout-before":
            raise TimeoutError()
        receipt = original(preview, data)
        if mode == "timeout-after":
            raise TimeoutError()
        if mode == "wrong-receipt":
            return replace(receipt, operation_id="wrong")
        if mode == "wrong-source":
            return replace(receipt, asset=replace(receipt.asset, url="https://evil.example/"))
        raise ToolExecutionCancelled()
    store.publish = Mock(side_effect=dispatch)
    assert service.apply(p.confirmation).state == "uncertain"
    with pytest.raises(d.DownloadPracticeError):
        service.stage("table")
    with pytest.raises(d.DownloadPracticeError):
        service.plan_open("notes")
    with pytest.raises(d.DownloadPracticeError):
        service.apply(p.confirmation)
    assert service.reconcile().state == ("uncertain" if mode == "timeout-before" else "saved")
    store.publish.assert_called_once()


@pytest.mark.parametrize("point", [0, 1, 2, 3])
def test_cancellation_stops_or_leaves_uncertain_no_retry(scenario, monkeypatch, point):
    service, fixture, store, _ = scenario
    p = service.stage("notes")
    check = Mock(side_effect=[None]*point + [ToolExecutionCancelled()])
    monkeypatch.setattr(d, "check_tool_cancellation", check)
    fixture.fetch = Mock(wraps=fixture.fetch)
    if point < 2:
        with pytest.raises(d.DownloadPracticeError, match="cancelled"):
            service.apply(p.confirmation)
        assert not Path(p.destination.path).exists()
    else:
        assert service.apply(p.confirmation).state == "uncertain"
        assert Path(p.destination.path).exists() == (point == 3)
    with pytest.raises(d.DownloadPracticeError):
        service.apply(p.confirmation)
    assert fixture.fetch.call_count == (0 if point == 0 else 1)
    assert not any(x.name.startswith(".stage-") for x in store.root.iterdir())


def test_concurrent_save_confirmation_at_most_once(scenario):
    service, fixture, _, _ = scenario
    p = service.stage("notes")
    original = fixture.fetch
    started, go = Event(), Event()
    def slow(asset):
        started.set()
        assert go.wait(5)
        return original(asset)
    fixture.fetch = Mock(side_effect=slow)
    def apply():
        try:
            return service.apply(p.confirmation).state
        except d.DownloadPracticeError as exc:
            return exc.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(apply)
        assert started.wait(5)
        second = pool.submit(apply)
        go.set()
        assert sorted([first.result(5), second.result(5)]) == ["missing", "saved"]
    fixture.fetch.assert_called_once()


def test_stage_write_failure_has_no_published_or_partial_file(scenario, monkeypatch):
    service, _, store, _ = scenario
    p = service.stage("notes")
    monkeypatch.setattr(d.os, "fsync", Mock(side_effect=OSError("private error")))
    assert service.apply(p.confirmation).state == "uncertain"
    assert not list(store.root.iterdir())
    assert not Path(p.destination.path).exists()


def test_no_overwrite_across_other_assets_and_reset(scenario):
    service, _, store, _ = scenario
    p = service.stage("notes")
    assert service.apply(p.confirmation).state == "saved"
    q = service.stage("table")
    assert service.apply(q.confirmation).state == "saved"
    old_root = store.root
    assert len(list(old_root.iterdir())) == 2
    assert service.clear()
    r = service.stage("notes")
    assert r.asset.scope != p.asset.scope and r.destination.root != p.destination.root
    assert not old_root.exists()


def test_open_content_never_network_model_or_external_app(monkeypatch, scenario):
    service, fixture, store, _ = scenario
    console = Mock()
    network = Mock(side_effect=AssertionError("network"))
    cli = ResearchCommands(console, ResearchSession(reader=network), download_practice=service)
    def inputs():
        yield "/web download list"
        yield "/web download stage notes"
        yield "/web download preview"
        yield "/web download save " + service.preview().confirmation
        yield "/web download open notes"
        yield "/web download read " + service.preview().confirmation
        yield "/web download status"
        yield "/clear"
        yield "/web download status"
        yield "/exit"
    console.input.side_effect = inputs()
    router = Mock()
    router.create.return_value.model = "test-model"
    monkeypatch.setattr(main, "Console", lambda: console)
    monkeypatch.setattr(main, "load_settings", lambda: Settings(LLM_PROVIDER="test"))
    monkeypatch.setattr(main, "LLMRouter", lambda: router)
    monkeypatch.setattr(main, "ResearchCommands", lambda _: cli)
    # No child process or socket initiated by the synthetic download service.
    monkeypatch.setattr(socket, "socket", Mock(side_effect=AssertionError("socket")))
    monkeypatch.setattr(subprocess, "run", Mock(side_effect=AssertionError("subprocess")))
    assert main.main() == 0
    messages = "\n".join(str(call.args[0]) for call in console.print.call_args_list)
    assert "Synthetic file saved and verified" in messages
    assert "NEON synthetic practice notes." in messages
    assert "No synthetic download attempt" in messages
    assert store.root is None
    router.create.return_value.generate.assert_not_called()
    network.assert_not_called()
    socket.socket.assert_not_called()
    subprocess.run.assert_not_called()


def test_expiry_during_fetch_does_not_publish(scenario):
    service, fixture, store, tick = scenario
    p = service.stage("notes")
    original = fixture.fetch
    def delayed(asset):
        tick[0] = 91
        return original(asset)
    fixture.fetch = Mock(side_effect=delayed)
    store.publish = Mock(wraps=store.publish)
    with pytest.raises(d.DownloadPracticeError, match="expired"):
        service.apply(p.confirmation)
    store.publish.assert_not_called()
    assert not Path(p.destination.path).exists()


@pytest.mark.parametrize("point", [0, 1])
def test_cancelled_open_does_not_return_content(scenario, monkeypatch, point):
    service, _, store, _ = scenario
    p = service.stage("notes")
    assert service.apply(p.confirmation).state == "saved"
    o = service.plan_open("notes")
    store.read_verified = Mock(wraps=store.read_verified)
    monkeypatch.setattr(d, "check_tool_cancellation",
                        Mock(side_effect=[None]*point+[ToolExecutionCancelled()]))
    with pytest.raises(d.DownloadPracticeError, match="cancelled"):
        service.open(o.confirmation)
    assert store.read_verified.call_count == point
    with pytest.raises(d.DownloadPracticeError):
        service.open(o.confirmation)


def test_open_expires_during_verified_read(scenario):
    service, _, store, tick = scenario
    p = service.stage("notes")
    assert service.apply(p.confirmation).state == "saved"
    o = service.plan_open("notes")
    original = store.read_verified
    def delayed(receipt):
        tick[0] = 91
        return original(receipt)
    store.read_verified = Mock(side_effect=delayed)
    with pytest.raises(d.DownloadPracticeError, match="expired"):
        service.open(o.confirmation)
    assert service.preview() is None


def test_invalid_receipt_never_reconciles_or_opens(scenario):
    service, fixture, store, _ = scenario
    p = service.stage("notes")
    store.publish = Mock(side_effect=TimeoutError())
    assert service.apply(p.confirmation).state == "uncertain"
    store.receipt = Mock(return_value=d.Receipt(p.operation_id, p.asset,
                         replace(p.destination, path="elsewhere"), (1,1)))
    assert service.reconcile().state == "uncertain"
    store.publish.assert_called_once()
    with pytest.raises(d.DownloadPracticeError):
        service.plan_open("notes")
