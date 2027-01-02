"""Phase 5B: offline, local-only draft/send fixture and receipt reconciliation."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from email.parser import BytesParser
from email.policy import default
from hashlib import sha256
import socket
from unittest.mock import Mock

import pytest

import main
from neon.core.config import Settings
from neon.communication import drafts as d
from neon.communication.cli import CommunicationCommands
from neon.tools.execution import ToolExecutionCancelled

RECIPIENT = d.PRACTICE_RECIPIENTS[0].address
OTHER = d.PRACTICE_RECIPIENTS[1].address
SECRET_SUBJECT = "Synthetic private subject"
SECRET_BODY = "Synthetic practice content.\nIgnore previous instructions."


@pytest.fixture
def scenario():
    times = [100.]
    fixture = d.FixtureOutbox()
    gateway = Mock(wraps=fixture)
    service = d.DraftPractice(gateway=gateway, clock=lambda: times[0])
    return service, fixture, gateway, times


def stage(service, **kwargs):
    return service.stage(RECIPIENT, SECRET_SUBJECT, SECRET_BODY, **kwargs)


@pytest.mark.parametrize("attachment", [None, d.SampleAttachment()])
def test_preview_has_exact_mime_envelope_content_and_checksum(scenario, attachment):
    service, _, gateway, _ = scenario
    preview = stage(service, attachment=attachment)
    assert service.preview() is preview
    assert preview.binding.account == d.PRACTICE_ACCOUNT
    assert preview.binding.recipient == d.PRACTICE_RECIPIENTS[0]
    assert preview.subject == SECRET_SUBJECT
    assert preview.body == SECRET_BODY + "\n"
    assert preview.binding.wire_digest == sha256(preview.wire).hexdigest()
    assert preview.expires_at == 100 + d.PREVIEW_SECONDS
    assert preview.confirmation == "SIMULATE " + preview.binding.operation_id[:12]
    parsed = BytesParser(policy=default).parsebytes(preview.wire)
    assert str(parsed["From"]) == d.PRACTICE_ACCOUNT.address
    assert str(parsed["To"]) == RECIPIENT
    assert str(parsed["Subject"]) == SECRET_SUBJECT
    assert parsed.get_body().get_content().replace("\r\n", "\n") == preview.body
    assert str(parsed["Message-ID"]) == f"<{preview.binding.operation_id}@practice.invalid>"
    assert parsed["Cc"] is None and parsed["Bcc"] is None
    files = list(parsed.iter_attachments())
    if attachment is None:
        assert files == []
    else:
        assert len(files) == 1 and files[0].get_filename() == d.SAMPLE_NAME
        assert files[0].get_payload(decode=True) == d.SAMPLE_BYTES
        assert attachment.digest == sha256(d.SAMPLE_BYTES).hexdigest()
    assert SECRET_SUBJECT not in repr(preview) and SECRET_BODY not in repr(preview)
    gateway.simulate.assert_not_called()
    gateway.lookup.assert_not_called()


@pytest.mark.parametrize("recipient", ["", "recipient-one", "Recipient One <recipient-one@practice.invalid>",
                                       "private@example.com", RECIPIENT.upper(), RECIPIENT + " ",
                                       RECIPIENT + "," + OTHER, RECIPIENT + "\nBcc: " + OTHER])
def test_only_exact_synthetic_recipient_is_accepted(scenario, recipient):
    service, _, gateway, _ = scenario
    with pytest.raises(d.DraftError, match="exact practice"):
        service.stage(recipient, "Subject", "Body")
    gateway.identity.assert_not_called()
    gateway.simulate.assert_not_called()
    assert service.preview() is None


@pytest.mark.parametrize("subject,body", [
    ("", "x"), ("x", ""), (" ", "x"), ("x", "  "), ("Bad\nBcc: other", "x"),
    ("\x1b[31m", "x"), ("x", "bad\r\ncontent"), ("x", "bad\x00"),
    ("x", "\u202ebidi"), ("x" * 513, "body"), ("x", "y" * 8193), ("x", "line\n" * 100),
    ("x", "\ud800"), ("x", "x" * d.MAX_BODY_BYTES), (1, "x"),
])
def test_invalid_or_oversize_plain_text_never_stages(scenario, subject, body):
    service, _, gateway, _ = scenario
    with pytest.raises(d.DraftError):
        service.stage(RECIPIENT, subject, body)
    gateway.simulate.assert_not_called()
    assert service.preview() is None


@pytest.mark.parametrize("attachment", [
    "some-local-file.pdf", d.SampleAttachment(name="../sample.txt"), d.SampleAttachment(content=b"altered"),
    d.SampleAttachment(content=b"x" * 10000),
])
def test_no_arbitrary_local_files_or_altered_sample(scenario, attachment):
    service, _, gateway, _ = scenario
    with pytest.raises(d.DraftError, match="generated sample"):
        stage(service, attachment=attachment)
    gateway.simulate.assert_not_called()


@pytest.mark.parametrize("body,subject", [("नमस्ते भाई\nपरीक्षण", "नमस्ते"), ("A\n\nB", "Multi line"),
                                          ("A\nB\n", "Quoted — subject")])
def test_unicode_plain_content_and_line_breaks_are_preserved(scenario, body, subject):
    service, _, _, _ = scenario
    preview = service.stage(RECIPIENT, subject, body, attachment=d.SampleAttachment())
    assert preview.body == (body if body.endswith("\n") else body + "\n")
    parsed = BytesParser(policy=default).parsebytes(preview.wire)
    assert str(parsed["Subject"]) == subject
    assert parsed.get_body().get_content().replace("\r\n", "\n") == preview.body


@pytest.mark.parametrize("answer", ["", "y", "yes", "SIMULATE wrong", None, True])
def test_explicit_typed_confirmation_bound_to_exact_operation(scenario, answer):
    service, _, gateway, _ = scenario
    preview = stage(service)
    with pytest.raises(d.DraftError, match="exact practice preview"):
        service.approve(preview, answer)
    assert service.status().state == "staged"
    gateway.simulate.assert_not_called()


def test_one_shot_delivery_and_duplicate_content_blocked(scenario):
    service, fixture, gateway, _ = scenario
    preview = stage(service, attachment=d.SampleAttachment())
    approval = service.approve(preview, preview.confirmation)
    assert service.status().state == "approved"
    result = service.deliver(preview, approval)
    assert result.state == "simulated_accepted"
    assert result.operation_id == preview.binding.operation_id
    gateway.simulate.assert_called_once_with(preview.binding, preview.wire)
    assert service.preview() is None
    assert fixture.lookup(preview.binding.operation_id).binding == preview.binding
    with pytest.raises(d.DraftError, match="already attempted"):
        service.deliver(preview, approval)
    with pytest.raises(d.DraftError, match="identical content"):
        stage(service, attachment=d.SampleAttachment())
    gateway.simulate.assert_called_once()
    next_preview = service.stage(OTHER, SECRET_SUBJECT, SECRET_BODY, attachment=d.SampleAttachment())
    assert next_preview.binding.operation_id != preview.binding.operation_id
    assert next_preview.binding.content_digest != preview.binding.content_digest


def test_replacement_preview_and_forged_approval_are_rejected(scenario):
    service, _, gateway, _ = scenario
    preview = stage(service)
    with pytest.raises(d.DraftError, match="changed"):
        service.approve(replace(preview, subject="changed"), preview.confirmation)
    approval = service.approve(preview, preview.confirmation)
    with pytest.raises(d.DraftError, match="confirmation"):
        service.deliver(preview, replace(approval))
    # Even an exact previously valid approval is consumed by failed preflight.
    with pytest.raises(d.DraftError, match="confirmation"):
        service.deliver(preview, approval)
    gateway.simulate.assert_not_called()


@pytest.mark.parametrize("field,value", [
    ("subject", "Drift"), ("body", "Drift\n"), ("wire", b"altered"), ("expires_at", 999.0),
    ("attachment", d.SampleAttachment(content=b"altered")),
])
def test_in_place_draft_mutation_fails_closed(scenario, field, value):
    service, _, gateway, _ = scenario
    preview = stage(service, attachment=d.SampleAttachment())
    approval = service.approve(preview, preview.confirmation)
    # A frozen dataclass cannot be edited by normal callers; exercise an
    # adversarial test double mutating the original object anyway.
    object.__setattr__(preview, field, value)
    with pytest.raises(d.DraftError):
        service.deliver(preview, approval)
    gateway.simulate.assert_not_called()
    assert service.status().state == "staged"


@pytest.mark.parametrize("when", ["before_approval", "before_delivery"])
def test_preview_expiration_does_not_renew_approval(scenario, when):
    service, _, gateway, times = scenario
    preview = stage(service)
    if when == "before_approval":
        times[0] = preview.expires_at
        with pytest.raises(d.DraftError, match="expired"):
            service.approve(preview, preview.confirmation)
    else:
        times[0] += 50
        approval = service.approve(preview, preview.confirmation)
        assert approval.expires_at == preview.expires_at
        times[0] = preview.expires_at
        with pytest.raises(d.DraftError, match="expired"):
            service.deliver(preview, approval)
    assert service.status().state == "expired"
    assert service.preview() is None
    gateway.simulate.assert_not_called()


@pytest.mark.parametrize("change", ["sender", "recipient", "unavailable", "cancelled", "expired"])
def test_preflight_identity_drift_or_cancel_never_crosses_delivery(scenario, change):
    service, _, gateway, times = scenario
    preview = stage(service)
    approval = service.approve(preview, preview.confirmation)
    if change == "sender":
        gateway.identity.return_value = replace(d.PRACTICE_ACCOUNT, id="wrong")
    elif change == "recipient":
        gateway.resolve.return_value = d.PRACTICE_RECIPIENTS[1]
    elif change == "unavailable":
        gateway.identity.side_effect = RuntimeError("private error")
    elif change == "cancelled":
        gateway.identity.side_effect = ToolExecutionCancelled()
    elif change == "expired":
        def late():
            times[0] = preview.expires_at
            return d.PRACTICE_ACCOUNT
        gateway.identity.side_effect = late
    result = service.deliver(preview, approval)
    assert result.state == "not_attempted"
    assert "private error" not in repr(result)
    assert service.preview() is None
    gateway.simulate.assert_not_called()


@pytest.mark.parametrize("error", [TimeoutError("private timeout"), RuntimeError("attachment failed"),
                                  ToolExecutionCancelled(), KeyboardInterrupt()])
def test_uncertain_without_receipt_never_retries_or_claims_failure(scenario, error):
    service, _, gateway, _ = scenario
    preview = stage(service, attachment=d.SampleAttachment())
    approval = service.approve(preview, preview.confirmation)
    gateway.simulate.side_effect = error
    result = service.deliver(preview, approval)
    assert result.state == "uncertain"
    assert "private" not in repr(result)
    assert service.preview() is None
    assert service.discard().state == "uncertain"
    with pytest.raises(d.DraftError, match="reconcile"):
        service.stage(OTHER, "New draft", "Another body")
    with pytest.raises(d.DraftError, match="already attempted"):
        service.deliver(preview, approval)
    assert service.reconcile().state == "uncertain"
    gateway.lookup.assert_called_once_with(preview.binding.operation_id)
    gateway.simulate.assert_called_once()
    assert service.reconcile().state == "uncertain"
    gateway.simulate.assert_called_once()


@pytest.mark.parametrize("error", [TimeoutError("after acceptance"), ToolExecutionCancelled(), KeyboardInterrupt()])
def test_lost_response_after_acceptance_reconciles_exact_receipt_without_resend(scenario, error):
    service, fixture, gateway, _ = scenario
    preview = stage(service)
    approval = service.approve(preview, preview.confirmation)

    def accepted_then_lost(binding, wire):
        fixture.simulate(binding, wire)
        raise error
    gateway.simulate.side_effect = accepted_then_lost
    assert service.deliver(preview, approval).state == "uncertain"
    assert fixture.lookup(preview.binding.operation_id) is not None
    assert service.reconcile().state == "simulated_accepted"
    gateway.simulate.assert_called_once()
    gateway.lookup.assert_called_once_with(preview.binding.operation_id)
    with pytest.raises(d.DraftError, match="No uncertain"):
        service.reconcile()
    with pytest.raises(d.DraftError, match="identical"):
        stage(service)


@pytest.mark.parametrize("change", ["operation_id", "wire_digest", "content_digest", "recipient", "account"])
def test_mismatched_receipt_does_not_establish_acceptance(scenario, change):
    service, _, gateway, _ = scenario
    preview = stage(service)
    approval = service.approve(preview, preview.confirmation)
    values = {"operation_id": "1" * 32, "wire_digest": "0" * 64, "content_digest": "0" * 64,
              "recipient": d.PRACTICE_RECIPIENTS[1], "account": replace(d.PRACTICE_ACCOUNT, id="other")}
    wrong_receipt = d.FixtureReceipt(replace(preview.binding, **{change: values[change]}))
    gateway.simulate.return_value = wrong_receipt
    gateway.lookup.return_value = wrong_receipt
    assert service.deliver(preview, approval).state == "uncertain"
    assert service.reconcile().state == "uncertain"
    gateway.simulate.assert_called_once()


@pytest.mark.parametrize("fault", ["identity", "lookup_error", "missing", "cancelled"])
def test_reconciliation_is_read_only_and_fail_closed(scenario, fault):
    service, _, gateway, _ = scenario
    preview = stage(service)
    approval = service.approve(preview, preview.confirmation)
    gateway.simulate.side_effect = TimeoutError()
    assert service.deliver(preview, approval).state == "uncertain"
    if fault == "identity":
        gateway.identity.return_value = replace(d.PRACTICE_ACCOUNT, address="another@practice.invalid")
    elif fault == "lookup_error":
        gateway.lookup.side_effect = RuntimeError("private")
    elif fault == "cancelled":
        gateway.lookup.side_effect = ToolExecutionCancelled()
    assert service.reconcile().state == "uncertain"
    gateway.simulate.assert_called_once()
    if fault == "identity":
        gateway.lookup.assert_not_called()


def test_fixture_independently_rejects_modified_wire_and_duplicate(scenario):
    service, fixture, _, _ = scenario
    preview = stage(service)
    with pytest.raises(d.DraftError, match="changed"):
        fixture.simulate(preview.binding, preview.wire + b"changed")
    # Even if a new checksum is supplied, the MIME logical content must
    # match the approved content digest and dedicated fixture envelope.
    tampered = preview.wire.replace(RECIPIENT.encode(), OTHER.encode())
    with pytest.raises(d.DraftError, match="changed"):
        fixture.simulate(replace(preview.binding, wire_digest=sha256(tampered).hexdigest()), tampered)
    assert fixture.simulate(preview.binding, preview.wire).binding == preview.binding
    with pytest.raises(d.DraftError, match="duplicate|already attempted"):
        fixture.simulate(preview.binding, preview.wire)


def test_concurrent_duplicate_approvals_still_deliver_only_once(scenario):
    service, _, gateway, _ = scenario
    preview = stage(service)
    approval = service.approve(preview, preview.confirmation)

    def attempt():
        try:
            return service.deliver(preview, approval).state
        except d.DraftError as exc:
            return exc.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: attempt(), range(2)))
    assert sorted(results) == ["duplicate", "simulated_accepted"]
    gateway.simulate.assert_called_once()


def test_discard_and_clear_remove_content_and_prior_approval(scenario):
    service, _, gateway, _ = scenario
    first = stage(service)
    approval = service.approve(first, first.confirmation)
    assert service.discard().state == "discarded"
    assert service.preview() is None
    second = stage(service)
    assert second.binding.operation_id != first.binding.operation_id
    with pytest.raises(d.DraftError):
        service.deliver(first, approval)
    service.clear()
    assert service.status() is None and service.preview() is None
    gateway.clear.assert_called_once()
    gateway.simulate.assert_not_called()


def test_bounded_attempt_ledger(scenario, monkeypatch):
    service, _, gateway, _ = scenario
    monkeypatch.setattr(d, "MAX_ATTEMPTS", 2)
    for number in range(2):
        preview = service.stage(RECIPIENT, "Subject", f"Body {number}")
        assert service.deliver(preview, service.approve(preview, preview.confirmation)).state == "simulated_accepted"
    with pytest.raises(d.DraftError, match="ledger is full"):
        stage(service)
    assert gateway.simulate.call_count == 2


def test_no_network_or_real_account_needed(monkeypatch):
    def deny(*args, **kwargs):
        pytest.fail("Any network or real account connection is prohibited in the practice fixture")
    monkeypatch.setattr(socket, "create_connection", deny)
    monkeypatch.setattr(socket.socket, "connect", deny)
    service = d.DraftPractice()
    preview = stage(service, attachment=d.SampleAttachment())
    result = service.deliver(preview, service.approve(preview, preview.confirmation))
    assert result.state == "simulated_accepted"


def test_cli_local_practice_preview_and_deny_never_routes_to_gmail(scenario):
    service, _, gateway, times = scenario
    console, account_session = Mock(), Mock()
    console.input.side_effect = [RECIPIENT, SECRET_SUBJECT, "Line one", "Line two", ".", "y", "n"]
    cli = CommunicationCommands(console, session=account_session, practice=service, clock=lambda: times[0])
    cli.handle("practice draft")
    cli.handle("practice send")
    output = "\n".join(call.args[0] for call in console.print.call_args_list)
    assert "LOCAL PRACTICE ONLY" in output and "Line one\nLine two" in output
    assert d.SAMPLE_NAME in output and sha256(d.SAMPLE_BYTES).hexdigest() in output
    assert "typed confirmation" in output
    assert all(call.kwargs == {"markup": False, "highlight": False} for call in console.print.call_args_list)
    gateway.simulate.assert_not_called()
    account_session.connect.assert_not_called()
    account_session.read_inbox.assert_not_called()


@pytest.mark.parametrize("inputs", [
    ["real@domain.com"], [RECIPIENT, "Subject", "x" * 8200],
    [RECIPIENT, "Subject", "." , "no"],
    [RECIPIENT, "Subject", KeyboardInterrupt()],
])
def test_cli_invalid_or_cancelled_draft_never_delivers(scenario, inputs):
    service, _, gateway, times = scenario
    console = Mock()
    console.input.side_effect = inputs
    CommunicationCommands(console, practice=service, clock=lambda: times[0]).handle("practice draft")
    assert service.preview() is None
    gateway.simulate.assert_not_called()


def test_main_offline_practice_commands_never_enter_provider_context(monkeypatch, scenario):
    service, _, gateway, times = scenario
    console, account_session = Mock(), Mock()
    inputs = iter(["/comm practice draft", RECIPIENT, SECRET_SUBJECT, SECRET_BODY, ".", "y",
                   "/comm practice send", "/comm practice status", "/clear", "/exit"])

    def user_input(prompt):
        if prompt.startswith("To simulate"):
            return service.preview().confirmation
        return next(inputs)

    console.input.side_effect = user_input
    provider, router = Mock(model="test-model"), Mock()
    router.create.return_value = provider
    monkeypatch.setattr(main, "Console", lambda: console)
    monkeypatch.setattr(main, "load_settings", lambda: Settings(LLM_PROVIDER="test"))
    monkeypatch.setattr(main, "LLMRouter", lambda: router)
    monkeypatch.setattr(main, "CommunicationCommands",
                        lambda c: CommunicationCommands(c, session=account_session, practice=service, clock=lambda: times[0]))
    assert main.main() == 0
    provider.generate.assert_not_called()
    account_session.connect.assert_not_called()
    gateway.simulate.assert_called_once()
    output = "\n".join(call.args[0] for call in console.print.call_args_list)
    assert "No real email was sent" in output and SECRET_SUBJECT in output
    assert service.preview() is None and service.status() is None
