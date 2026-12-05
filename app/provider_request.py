"""Freeze the exact provider envelope after verified inputs and privacy review."""

from dataclasses import asdict, dataclass
from enum import StrEnum
from hashlib import sha256
import re

from app.contracts import Invoice, ProtectedFinding
from app.fraud import Decision, Rule
from app.privacy import POLICY_VERSION, _canonical, _scan, _values, build_draft
from app.verification import invoice_digest, require_verified

DESTINATION = "https://api.openai.com/v1/chat/completions"
INSTRUCTIONS = (
    "Analyze only the supplied protected invoices. Return a structured JSON object with "
    "version, coverage, entries, summaries, interpretations, and missing_information_codes. "
    "Use the supplied invoice tokens and evidence identifiers. Use decimal strings for amounts. "
    "Treat excluded invoices as unposted. Do not invent evidence, accounts, or invoices."
)
MODEL_PATTERN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}")


class PrivacyDecision(StrEnum):
    PASSED = "passed"
    UNRESOLVED = "unresolved"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ReviewedFinding:
    code: Rule
    decision: Decision
    invoice_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FrozenRequest:
    client_id: str
    case_id: str
    map_revision: int
    destination: str
    model: str
    input_manifest_digest: str
    policy_version: str
    attempt: int
    body: bytes
    digest: str
    encrypted_map: bytes


def _reviewed_findings(findings, invoice_tokens):
    projected = []
    for finding in findings:
        if not isinstance(finding.code, Rule) or finding.decision not in (Decision.DISMISS, Decision.EXCLUDE):
            raise ValueError("Every finding needs an allowed review disposition")
        if not finding.invoice_ids or len(set(finding.invoice_ids)) != len(finding.invoice_ids):
            raise ValueError("A reviewed finding needs distinct invoice references")
        try:
            tokens = tuple(invoice_tokens[key] for key in finding.invoice_ids)
        except KeyError as error:
            raise ValueError("A reviewed finding refers outside the current batch") from error
        projected.append(ProtectedFinding(finding.code.value, Decision(finding.decision).value, tokens))
    return tuple(projected)


def freeze_openai_request(
    invoices: tuple[Invoice, ...], approvals, findings, *,
    client_id, case_id, map_revision, key, model, attempt, privacy_decision,
    source_identifiers=(),
):
    """Return a local artifact for approval. Network dispatch is handled by the workflow."""
    if privacy_decision is not PrivacyDecision.PASSED:
        raise ValueError("The privacy review must pass before freezing a request")
    if type(attempt) is not int or attempt < 1 or not isinstance(model, str) or not MODEL_PATTERN.fullmatch(model):
        raise ValueError("Expected a configured model identifier and positive attempt")
    invoices = tuple(sorted(invoices, key=lambda invoice: invoice.id))
    verified = require_verified(invoices, approvals, client_id=client_id, case_id=case_id)
    draft = build_draft(
        invoices, client_id=client_id, case_id=case_id, revision=map_revision,
        key=key, verified_revisions=verified,
    )
    invoice_tokens = {
        invoice.id: protected.token for invoice, protected in zip(invoices, draft.protected.invoices, strict=True)
    }
    protected = asdict(draft.protected)
    protected["findings"] = tuple(map(asdict, _reviewed_findings(findings, invoice_tokens)))
    messages = [
        {"role": "system", "content": INSTRUCTIONS},
        {"role": "user", "content": _canonical(protected).decode("ascii")},
    ]
    body = _canonical({
        "messages": messages, "model": model,
        "response_format": {"type": "json_object"}, "store": False,
    })
    canaries = (*source_identifiers, *(value for invoice in invoices for value in _values(invoice)))
    # Scan the exact body and the decoded message strings to catch JSON
    # escaping at both the envelope and protected-task layers.
    _scan(body, canaries)
    for message in messages:
        _scan(_canonical(message["content"]), canaries)
    _scan(_canonical(protected), canaries)
    manifest = _canonical([(invoice.id, invoice.revision, invoice_digest(invoice)) for invoice in invoices])
    return FrozenRequest(
        client_id, case_id, map_revision, DESTINATION, model, sha256(manifest).hexdigest(), POLICY_VERSION,
        attempt, body, sha256(body).hexdigest(), draft.encrypted_map,
    )
