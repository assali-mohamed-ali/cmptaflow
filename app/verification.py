"""Immutable invoice corrections and content-bound reviewer attestations."""

from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json

from app.contracts import Correction, Direction, Observation
from app.ingestion import IntakeError, _amount, _text

LINE_AMOUNTS = frozenset({"quantity", "unit_price", "discount", "net", "vat_rate", "vat", "gross"})
TOTAL_AMOUNTS = frozenset({"net", "vat", "gross"})


@dataclass(frozen=True, slots=True)
class Verification:
    case_id: str
    client_id: str
    invoice_id: str
    revision: int
    invoice_digest: str
    reviewer: str
    approved_at: datetime


def _encode(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    raise TypeError(f"Unsupported invoice value: {type(value).__name__}")


def invoice_digest(invoice):
    data = asdict(invoice)
    # Existing ordinary invoice approvals keep their exact pre-credit-note digest.
    if data["document_type"] == "invoice" and data["origin_reference"] is None:
        data.pop("document_type")
        data.pop("origin_reference")
    payload = json.dumps(data, sort_keys=True, separators=(",", ":"), default=_encode)
    return sha256(payload.encode("utf-8")).hexdigest()


def _actor(actor):
    if not isinstance(actor, str) or not actor.strip():
        raise ValueError("A reviewer is required")
    return actor.strip()


def _correct_value(invoice, field, value):
    parts = field.split("/")
    if field == "/reference":
        return invoice.reference, replace(invoice, reference=_text(value) if value is not None else None)
    if field == "/issued_on":
        issued = date.fromisoformat(value) if value is not None else None
        return invoice.issued_on, replace(invoice, issued_on=issued)
    if len(parts) == 3 and parts[1] == "totals" and parts[2] in TOTAL_AMOUNTS:
        key = parts[2]
        amounts = replace(invoice.declared, **{key: _amount(value) if value is not None else None})
        return getattr(invoice.declared, key), replace(invoice, declared=amounts)
    if len(parts) == 4 and parts[1] == "lines" and parts[2].isascii() and parts[2].isdigit():
        index, key = int(parts[2]), parts[3]
        if index < len(invoice.lines) and (key in LINE_AMOUNTS or key == "description"):
            line = invoice.lines[index]
            parse = _text if key == "description" else _amount
            revised = replace(line, **{key: parse(value) if value is not None else None})
            return getattr(line, key), replace(invoice, lines=(*invoice.lines[:index], revised, *invoice.lines[index + 1:]))
    raise IntakeError("This field requires source replacement or a supported correction")


def correct(invoice, *, expected_revision, field, value, actor, reason):
    actor = _actor(actor)
    reason = _text(reason)
    if invoice.revision != expected_revision:
        raise ValueError("This invoice revision is stale")
    links = tuple(item for item in invoice.evidence if item.field == field)
    if not links:
        raise ValueError("A correction needs an existing source observation")
    original, revised = _correct_value(invoice, field, value)
    correction = Correction(
        field, str(original) if original is not None else None, value, actor, datetime.now(timezone.utc), reason,
    )
    evidence = tuple(
        replace(item, status=Observation.CORRECTED) if item.field == field else item for item in invoice.evidence
    )
    return replace(revised, revision=invoice.revision + 1, corrections=(*invoice.corrections, correction), evidence=evidence)


def approve(invoice, *, expected_revision, expected_digest, reviewer):
    reviewer = _actor(reviewer)
    actual = invoice_digest(invoice)
    if invoice.revision != expected_revision or actual != expected_digest:
        raise ValueError("The invoice has changed since review")
    return Verification(
        invoice.case_id, invoice.client_id, invoice.id, invoice.revision, actual, reviewer, datetime.now(timezone.utc),
    )


def require_verified(invoices, approvals, *, case_id, client_id, required_roles=(Direction.PURCHASE, Direction.SALE)):
    invoices = tuple(invoices)
    if not invoices or not set(required_roles).issubset({item.direction for item in invoices}):
        raise ValueError("The task's required invoices are missing")
    if any((item.case_id, item.client_id) != (case_id, client_id) for item in invoices):
        raise ValueError("Invoice belongs to another case")
    expected = {(item.id, item.revision): invoice_digest(item) for item in invoices}
    if len(expected) != len(invoices) or len({item.id for item in invoices}) != len(invoices):
        raise ValueError("Expected one current revision per invoice")
    approved = {
        (item.invoice_id, item.revision): item.invoice_digest for item in approvals
        if (item.case_id, item.client_id) == (case_id, client_id) and item.reviewer.strip()
        and (item.invoice_id, item.revision) in expected
    }
    if expected != approved:
        raise ValueError("Every current invoice revision requires verification")
    return frozenset(expected)
