"""Offline qualification for scoped, opt-in SQLite personal memory."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import os
import sqlite3
from threading import Event
from unittest.mock import Mock

import pytest

import main
from neon.core.config import Settings
from neon.memory import persistent as m
from neon.memory.cli import MemoryCommands
from neon.tools.execution import ToolExecutionCancelled

NOW = 1_800_000_000


@pytest.fixture
def scenario(tmp_path):
    root = tmp_path / "private-memory"
    store = m.MemoryStore(root)
    clock = [NOW, 0.]
    session = m.MemorySession(store, lambda: clock[0], lambda: clock[1])
    return session, store, root, clock


def enable(session):
    p = session.enable_preview()
    assert session.confirm(p.confirmation) == p


def save(session, category="preference", key="language", value="hinglish", days=7):
    plan = session.stage_set(category, key, value, days)
    return session.confirm(plan.confirmation)


def sql(path, statement, params=()):
    with sqlite3.connect(path) as conn:
        return conn.execute(statement, params).fetchall()


def test_off_by_default_and_no_storage_until_consent(scenario):
    s, store, root, _ = scenario
    assert not s.enabled and s.profile == "default"
    assert not root.exists()
    with pytest.raises(m.PersistentMemoryError, match="off"):
        s.entries()
    with pytest.raises(m.PersistentMemoryError, match="off"):
        s.stage_set("preference", "language", "hinglish", 7)
    with pytest.raises(m.PersistentMemoryError, match="off"):
        s.stage_delete("preference", "language")
    p = s.enable_preview()
    assert p.path == str(store.path("default")) and not root.exists()
    assert not s.enabled
    s.confirm(p.confirmation)
    assert s.enabled and store.path("default").is_file()
    assert s.entries() == ()
    with pytest.raises(m.PersistentMemoryError):
        s.confirm(p.confirmation)


@pytest.mark.parametrize("profile", [
    "", None, [], "../outside", "work/other", "C:\\path", "a:b", "a b", "A", "a.", "x"*33,
    "a\n", "a\u202e", "-work", "1work", "work_1",
])
def test_profile_slug_and_no_path_creation(scenario, profile):
    s, _, root, _ = scenario
    with pytest.raises(m.PersistentMemoryError, match="profile slug"):
        s.select(profile)
    assert s.profile == "default" and not root.exists()


@pytest.mark.parametrize("mode", ["wrong", "wrong-type", "expired", "discard", "clear", "switch", "tampered"])
def test_consent_is_exact_fresh_scoped_and_consumed(scenario, mode):
    s, _, root, clock = scenario
    p = s.enable_preview()
    if mode in {"wrong", "wrong-type"}:
        with pytest.raises(m.PersistentMemoryError):
            s.confirm("ENABLE wrong" if mode == "wrong" else [p.confirmation])
    elif mode == "expired":
        clock[1] = 90
    elif mode == "discard":
        s.discard()
    elif mode == "clear":
        s.clear()
    elif mode == "switch":
        s.select("work")
    else:
        object.__setattr__(p, "path", "/outside")
    with pytest.raises(m.PersistentMemoryError):
        s.confirm(p.confirmation)
    assert not s.enabled and not root.exists()


@pytest.mark.parametrize("category,key,value", [
    ("preference", "language", "hinglish"), ("preference","language","en"),
    ("preference","language","hi"), ("preference","language","auto"),
    ("preference","answer-style","short"), ("preference","answer-style","balanced"),
    ("preference","answer-style","detailed"), ("preference","theme","dark"),
    ("preference","theme","light"), ("preference","theme","system"),
    ("preference","editor","vscode"), ("preference","editor","notepad"),
    ("preference","editor","other"), ("project","neon","active"),
    ("project","neon","paused"), ("project","neon","completed"),
    ("routine","study","daily"), ("routine","study","weekly"),
    ("routine","study","monthly"), ("routine","study","paused"),
])
def test_structured_entries_have_exact_provenance_and_retention(scenario, category, key, value):
    s, store, _, _ = scenario
    enable(s)
    p = s.stage_set(category,key,value,30)
    assert p.action == "create" and p.previous is None
    assert p.replacement.source == m.SOURCE
    assert p.replacement.created_at == p.replacement.updated_at == NOW
    assert p.replacement.expires_at == NOW + 30*86400
    assert s.entries() == ()  # no write before approval
    result = s.confirm(p.confirmation)
    assert result == p.replacement and s.entries() == (result,)
    assert sql(store.path("default"), "SELECT category,key,value,source FROM entries") == [(category,key,value,m.SOURCE)]


@pytest.mark.parametrize("category,key,value", [
    ("secret","password","123"), ("preference","email","user@example.com"),
    ("preference","language","password"), ("preference","language","Hinglish"),
    ("preference","language","hi\n"), ("preference","language","hi\u202e"),
    ("preference","language","hi;DELETE"), ("preference","language",None),
    ("preference","language",["en"]), ("preference","theme","https://example.com"),
    ("project","../file","active"), ("project","my project","active"),
    ("project","user@example.com","active"), ("project","x"*33,"active"),
    ("project","my-project","secret password"), ("project","sql'","active"),
    ("routine","study","09:00"), ("routine","study","daily\n"),
    ("routine","study","daily;DROP"), (None,"study","daily"),
    ("project",["neon"],"active"), ("routine","1study","daily"),
])
def test_arbitrary_text_and_sensitive_field_types_rejected(scenario, category,key,value):
    s, _, _, _ = scenario
    enable(s)
    with pytest.raises(m.PersistentMemoryError):
        s.stage_set(category,key,value,7)
    assert s.entries() == () and s.preview() is None


@pytest.mark.parametrize("ttl", [0, -1, 2, 91, 100000, True, "7", 7.0, None])
def test_retention_choices(scenario, ttl):
    s, _, _, _ = scenario
    enable(s)
    with pytest.raises(m.PersistentMemoryError, match="retention"):
        s.stage_set("preference","language","en",ttl)
    assert s.entries() == ()


@pytest.mark.parametrize("ttl", [1,7,30,90])
def test_expiry_boundary_physically_purged_on_enabled_access(scenario, ttl):
    s, store, _, clock = scenario
    enable(s)
    result = save(s, days=ttl)
    clock[0] = result.expires_at - 1
    assert s.entries() == (result,)
    s.clear()
    clock[0] = result.expires_at
    with pytest.raises(m.PersistentMemoryError, match="off"):
        s.entries()
    # No unattended cleanup while disabled.
    assert sql(store.path("default"), "SELECT COUNT(*) FROM entries") == [(1,)]
    enable(s)
    assert s.entries() == ()
    assert sql(store.path("default"), "SELECT COUNT(*) FROM entries") == [(0,)]


def test_edit_and_delete_preview_exact_revision(scenario):
    s, store, _, clock = scenario
    enable(s)
    first = save(s)
    clock[0] += 10
    p = s.stage_set("preference","language","en",30)
    assert p.action == "edit" and p.previous == first
    assert p.replacement.created_at == first.created_at
    assert p.replacement.updated_at == NOW+10
    assert p.replacement.revision != first.revision
    assert s.entries() == (first,)
    edited = s.confirm(p.confirmation)
    assert s.entries() == (edited,)
    delete = s.stage_delete("preference","language")
    assert delete.action == "delete" and delete.previous == edited and delete.replacement is None
    assert s.entries() == (edited,)
    assert s.confirm(delete.confirmation) is None
    assert s.entries() == ()
    assert sql(store.path("default"), "SELECT COUNT(*) FROM entries") == [(0,)]
    with pytest.raises(m.PersistentMemoryError):
        s.confirm(delete.confirmation)


def test_profile_isolation_and_persistence_after_restart(scenario):
    s, store, root, clock = scenario
    enable(s)
    first = save(s)
    s.select("work")
    assert not s.enabled
    with pytest.raises(m.PersistentMemoryError):
        s.entries()
    assert not store.path("work").exists()
    enable(s)
    assert s.entries() == ()
    second = save(s, value="en")
    assert store.path("work") != store.path("default")
    s.clear()
    restarted = m.MemorySession(m.MemoryStore(root), lambda:clock[0], lambda:clock[1])
    assert not restarted.enabled and restarted.profile == "default"
    enable(restarted)
    assert restarted.entries() == (first,)
    restarted.select("work")
    enable(restarted)
    assert restarted.entries() == (second,)
    assert len(list(root.glob("*.sqlite3"))) == 2


@pytest.mark.parametrize("mode", ["wrong","expired","discard","clear","switch","tamper","new-profile"])
def test_write_approval_invalidated(scenario, mode):
    s, store, _, clock = scenario
    enable(s)
    p = s.stage_set("preference","language","en",7)
    if mode == "wrong":
        with pytest.raises(m.PersistentMemoryError):
            s.confirm("SAVE wrong")
    elif mode == "expired":
        clock[1] = 90
    elif mode == "discard":
        s.discard()
    elif mode == "clear":
        s.clear()
    elif mode == "tamper":
        object.__setattr__(p,"replacement",replace(p.replacement,value="hi"))
    else:
        s.select("other")
        if mode == "new-profile":
            enable(s)
    with pytest.raises(m.PersistentMemoryError):
        s.confirm(p.confirmation)
    assert sql(store.path("default"),"SELECT COUNT(*) FROM entries") == [(0,)]


@pytest.mark.parametrize("attr,value", [
    ("profile","work"),("path","elsewhere"),("storage_identity",((0,0),(0,0))),
    ("action","delete"),("category","routine"),("key","private"),("expires",1000),
    ("expires","forever"),("confirmation","SAVE bad"),
])
def test_tampered_exact_preview(scenario, attr,value):
    s,store,_,_ = scenario
    enable(s)
    p = s.stage_set("preference","language","en",7)
    object.__setattr__(p,attr,value)
    with pytest.raises(m.PersistentMemoryError):
        s.confirm(p.confirmation)
    assert sql(store.path("default"),"SELECT COUNT(*) FROM entries") == [(0,)]


def test_pending_preview_not_replaced(scenario):
    s,_,_,_ = scenario
    enable(s)
    p = s.stage_set("preference","language","en",7)
    with pytest.raises(m.PersistentMemoryError,match="Discard"):
        s.stage_set("preference","theme","dark",7)
    assert s.preview() is p


def test_stale_edit_across_two_enabled_sessions(scenario):
    a,store,root,clock = scenario
    enable(a)
    first = save(a)
    b = m.MemorySession(m.MemoryStore(root),lambda:clock[0],lambda:clock[1])
    enable(b)
    preview = a.stage_set("preference","language","en",7)
    assert preview.previous == first
    other = save(b,value="hi")
    with pytest.raises(m.PersistentMemoryError,match="changed or expired"):
        a.confirm(preview.confirmation)
    assert a.entries() == (other,)


def test_stale_delete_after_expiration(scenario):
    s,store,_,clock = scenario
    enable(s)
    e = save(s,days=1)
    p = s.stage_delete(e.category,e.key)
    clock[0] = e.expires_at
    with pytest.raises(m.PersistentMemoryError,match="changed or expired"):
        s.confirm(p.confirmation)
    assert s.entries() == ()


def test_delete_nonexisting_and_expired_create_preview(scenario):
    s,_,_,clock = scenario
    enable(s)
    with pytest.raises(m.PersistentMemoryError):
        s.stage_delete("preference","language")
    p = s.stage_set("preference","language","en",1)
    clock[0] = p.replacement.expires_at
    with pytest.raises(m.PersistentMemoryError,match="changed or expired"):
        s.confirm(p.confirmation)
    assert s.entries() == ()


def test_limit_entries_and_edit_at_limit(scenario,monkeypatch):
    s,_,_,_ = scenario
    monkeypatch.setattr(m,"MAX_ENTRIES",2)
    enable(s)
    save(s)
    save(s,"project","neon","active",7)
    with pytest.raises(m.PersistentMemoryError,match="limit"):
        s.stage_set("routine","study","daily",7)
    save(s,value="hi")
    assert len(s.entries()) == 2


def test_backward_clock_refuses_read(scenario):
    s,_,_,clock = scenario
    enable(s)
    save(s)
    clock[0] -= 1
    with pytest.raises(m.PersistentMemoryError,match="storage"):
        s.entries()


@pytest.mark.parametrize("suffix",["-journal","-wal","-shm"])
def test_unverified_sidecar_blocks_access(scenario,suffix):
    s,store,_,_ = scenario
    enable(s)
    sidecar = Path(str(store.path("default"))+suffix)
    sidecar.write_bytes(b"unexpected")
    with pytest.raises(m.PersistentMemoryError,match="storage"):
        s.entries()
    assert sidecar.read_bytes() == b"unexpected"


@pytest.mark.parametrize("statement",[
    "CREATE TABLE unexpected(value TEXT)",
    "CREATE VIEW unexpected AS SELECT * FROM entries",
    "CREATE TRIGGER unexpected AFTER INSERT ON entries BEGIN DELETE FROM entries; END",
    "PRAGMA application_id=0",
    "PRAGMA user_version=99",
    "UPDATE profile SET id='other'",
])
def test_unexpected_schema_profile_or_triggers_fail_closed(scenario, statement):
    s,store,_,_ = scenario
    enable(s)
    save(s)
    sql(store.path("default"),statement)
    with pytest.raises(m.PersistentMemoryError,match="storage"):
        s.entries()
    assert sql(store.path("default"),"SELECT COUNT(*) FROM entries") == [(1,)]


@pytest.mark.parametrize("statement",[
    "UPDATE entries SET value='raw secret'",
    "UPDATE entries SET source='model'",
    "UPDATE entries SET revision='bad'",
    "UPDATE entries SET expires_at=updated_at",
    "UPDATE entries SET created_at=updated_at+1",
    "UPDATE entries SET key='weird secret'",
    "UPDATE entries SET category='unknown'",
    "UPDATE entries SET expires_at=updated_at+123",
])
def test_corrupt_records_fail_closed_without_exposing_content(scenario,statement):
    s,store,_,_ = scenario
    enable(s)
    save(s)
    sql(store.path("default"),statement)
    with pytest.raises(m.PersistentMemoryError,match="storage") as err:
        s.entries()
    assert "secret" not in str(err.value)


def test_unrelated_or_corrupt_file_not_reinitialized(scenario):
    s,store,root,_ = scenario
    root.mkdir(mode=0o700)
    path = store.path("default")
    path.write_bytes(b"not a database")
    if os.name != "nt":
        path.chmod(0o600)
    p = s.enable_preview()
    with pytest.raises(m.PersistentMemoryError):
        s.confirm(p.confirmation)
    assert path.read_bytes() == b"not a database" and not s.enabled


def test_db_replacement_after_consent(scenario):
    s,store,_,_ = scenario
    enable(s)
    save(s)
    p = store.path("default")
    other = p.with_name("old.sqlite3")
    p.rename(other)
    p.write_bytes(other.read_bytes())
    if os.name != "nt":
        p.chmod(0o600)
    with pytest.raises(m.PersistentMemoryError):
        s.entries()


def test_cross_profile_copy_cannot_open(scenario):
    s,store,_,_ = scenario
    enable(s)
    save(s)
    p = store.path("work")
    p.write_bytes(store.path("default").read_bytes())
    if os.name != "nt":
        p.chmod(0o600)
    s.select("work")
    plan = s.enable_preview()
    with pytest.raises(m.PersistentMemoryError):
        s.confirm(plan.confirmation)
    assert not s.enabled


def test_symlink_root_denied(scenario,tmp_path):
    s,_,root,_ = scenario
    target = tmp_path/"outside"
    target.mkdir(mode=0o700)
    try:
        root.symlink_to(target,target_is_directory=True)
    except (OSError,NotImplementedError):
        pytest.skip("symlink privilege unavailable")
    p = s.enable_preview()
    with pytest.raises(m.PersistentMemoryError):
        s.confirm(p.confirmation)
    assert list(target.iterdir()) == []


def test_db_hardlink_refused(scenario,tmp_path):
    s,store,_,_ = scenario
    enable(s)
    save(s)
    os.link(store.path("default"),tmp_path/"duplicate.sqlite3")
    with pytest.raises(m.PersistentMemoryError):
        s.entries()


@pytest.mark.skipif(os.name=="nt",reason="POSIX owner/mode qualification only")
@pytest.mark.parametrize("target",["root","file"])
def test_permissive_posix_permissions_rejected(scenario,target):
    s,store,root,_ = scenario
    enable(s)
    p = root if target=="root" else store.path("default")
    assert p.stat().st_mode & 0o077 == 0
    p.chmod(0o755 if target=="root" else 0o644)
    with pytest.raises(m.PersistentMemoryError):
        s.entries()


def test_oversize_database_rejected(scenario):
    s,store,_,_ = scenario
    enable(s)
    p = store.path("default")
    with p.open("ab") as file:
        file.write(b"x"*m.MAX_DB_BYTES)
    with pytest.raises(m.PersistentMemoryError,match="limit"):
        s.entries()


@pytest.mark.parametrize("point",[0,1,2])
def test_cancelled_write_rolls_back_and_consumes_preview(scenario,monkeypatch,point):
    s,store,_,_ = scenario
    enable(s)
    p = s.stage_set("preference","language","en",7)
    monkeypatch.setattr(m,"check_tool_cancellation",Mock(side_effect=[None]*point+[ToolExecutionCancelled()]))
    with pytest.raises(m.PersistentMemoryError,match="cancelled"):
        s.confirm(p.confirmation)
    assert sql(store.path("default"),"SELECT COUNT(*) FROM entries") == [(0,)]
    with pytest.raises(m.PersistentMemoryError):
        s.confirm(p.confirmation)


def test_concurrent_confirmation_commits_at_most_once(scenario):
    s,store,_,_ = scenario
    enable(s)
    p = s.stage_set("preference","language","en",7)
    original = store.change
    started,go = Event(),Event()
    def slow(*args):
        started.set()
        assert go.wait(5)
        return original(*args)
    store.change=Mock(side_effect=slow)
    def attempt():
        try:
            s.confirm(p.confirmation)
            return "saved"
        except m.PersistentMemoryError as exc:
            return exc.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        a=pool.submit(attempt)
        assert started.wait(5)
        b=pool.submit(attempt)
        go.set()
        assert sorted([a.result(5),b.result(5)])==["missing","saved"]
    store.change.assert_called_once()
    assert len(s.entries())==1


def test_cli_main_model_isolation_and_clear_preserves_data(monkeypatch,scenario):
    s,store,_,_=scenario
    console=Mock()
    cli=MemoryCommands(console,s)
    def inputs():
        yield "/memory status"
        yield "/memory list"
        yield "/memory enable"
        yield "/memory confirm "+s.preview().confirmation
        yield "/memory set preference language hinglish 30"
        yield "/memory preview"
        yield "/memory confirm "+s.preview().confirmation
        yield "/memory list"
        yield "/memory set preference language private-password 30"
        yield "/clear"
        yield "/memory list"
        yield "/exit"
    console.input.side_effect=inputs()
    router=Mock()
    router.create.return_value.model="test-model"
    monkeypatch.setattr(main,"Console",lambda:console)
    monkeypatch.setattr(main,"load_settings",lambda:Settings(LLM_PROVIDER="test"))
    monkeypatch.setattr(main,"LLMRouter",lambda:router)
    monkeypatch.setattr(main,"MemoryCommands",lambda _:cli)
    assert main.main()==0
    messages="\n".join(str(call.args[0]) for call in console.print.call_args_list)
    assert "Plaintext SQLite" in messages and "hinglish" in messages and "Consent: off" in messages
    assert "private-password" not in messages
    router.create.return_value.generate.assert_not_called()
    assert not s.enabled
    assert sql(store.path("default"),"SELECT value FROM entries")==[("hinglish",)]


def test_expiry_purge_only_applies_to_selected_profile(scenario):
    s,store,_,clock=scenario
    enable(s)
    e=save(s,days=1)
    s.select("work")
    enable(s)
    save(s,days=1)
    clock[0]=e.expires_at
    assert s.entries()==()
    assert sql(store.path("work"),"SELECT COUNT(*) FROM entries")==[(0,)]
    assert sql(store.path("default"),"SELECT COUNT(*) FROM entries")==[(1,)]
    s.select("default")
    enable(s)
    assert s.entries()==()


def test_database_symlink_refused_without_modifying_target(scenario,tmp_path):
    s,store,root,_=scenario
    root.mkdir(mode=0o700)
    target=tmp_path/"outside.sqlite3"
    target.write_bytes(b"untouched")
    if os.name!="nt":
        target.chmod(0o600)
    try:
        store.path("default").symlink_to(target)
    except (OSError,NotImplementedError):
        pytest.skip("symlink privilege unavailable")
    p=s.enable_preview()
    with pytest.raises(m.PersistentMemoryError):
        s.confirm(p.confirmation)
    assert target.read_bytes()==b"untouched" and not s.enabled


def test_missing_database_not_recreated_with_grant(scenario):
    s,store,_,_=scenario
    enable(s)
    p=store.path("default")
    p.unlink()
    with pytest.raises(m.PersistentMemoryError):
        s.entries()
    assert not p.exists()


def test_root_replacement_after_consent(scenario):
    s,store,root,_=scenario
    enable(s)
    old=root.with_name("old-root")
    root.rename(old)
    root.mkdir(mode=0o700)
    new=store.path("default")
    new.write_bytes((old/new.name).read_bytes())
    if os.name!="nt":
        new.chmod(0o600)
    with pytest.raises(m.PersistentMemoryError):
        s.entries()


def test_stale_create_after_another_session_inserts(scenario):
    a,store,root,clock=scenario
    enable(a)
    p=a.stage_set("preference","language","en",7)
    b=m.MemorySession(m.MemoryStore(root),lambda:clock[0],lambda:clock[1])
    enable(b)
    other=save(b,value="hi")
    with pytest.raises(m.PersistentMemoryError,match="changed or expired"):
        a.confirm(p.confirmation)
    assert a.entries()==(other,)


def test_no_db_recreation_if_previewed_consent_expires(scenario):
    s,store,root,clock=scenario
    s.enable_preview()
    clock[1]=90
    assert s.preview() is None and not root.exists()


def test_sqlite_secure_delete_and_no_wal(scenario):
    s,store,_,_=scenario
    enable(s)
    conn,_,_=store._connect("default")
    try:
        assert conn.execute("PRAGMA secure_delete").fetchone()==(1,)
        assert conn.execute("PRAGMA journal_mode").fetchone()==("delete",)
        assert conn.execute("PRAGMA trusted_schema").fetchone()==(0,)
    finally:
        conn.close()
