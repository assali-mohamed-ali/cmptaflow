"""Case-scoped pseudonyms and an allowlisted outbound projection."""

from dataclasses import asdict, dataclass
from decimal import Decimal
from hashlib import sha256
import hmac
import json
import secrets
import unicodedata

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.contracts import Direction, Invoice, ProtectedCase, ProtectedFinding, ProtectedInvoice, ProtectedLine
from app.fraud import Decision, Rule

TASK = "invoice_analysis"
POLICY_VERSION = "invoice-minimization-v1"
RESTORATION_FIELDS = ("reference", "supplier_name", "customer_name", "supplier_fiscal_ids", "customer_fiscal_ids")


def _canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")


def _normalize(value):
    return unicodedata.normalize("NFKC", value).strip().casefold()


def _amount(value):
    if not isinstance(value, Decimal) or not value.is_finite() or not -Decimal("999999999.999") <= value <= Decimal("999999999.999"):
        raise ValueError("A verified amount is missing or outside the supported range")
    if value.as_tuple().exponent < -6:
        raise ValueError("Amount precision exceeds the protected schema")
    return format(value, "f")


@dataclass(frozen=True, slots=True)
class PrivacyDraft:
    protected: ProtectedCase
    encrypted_map: bytes
    body: bytes
    digest: str


def _aad(client_id, case_id, revision):
    return _canonical([POLICY_VERSION, client_id, case_id, "identity_map", revision])


def _encrypt(key, mapping, aad):
    if len(key) != 32:
        raise ValueError("Expected a 256-bit key")
    nonce = secrets.token_bytes(12)
    return nonce + AESGCM(key).encrypt(nonce, _canonical(mapping), aad)


def decrypt_map(key, ciphertext, *, client_id, case_id, revision):
    if len(key) != 32 or len(ciphertext) < 28:
        raise ValueError("Invalid key or ciphertext")
    aad = _aad(client_id, case_id, revision)
    return json.loads(AESGCM(key).decrypt(ciphertext[:12], ciphertext[12:], aad))


def _token(case_key, reverse, kind, value):
    # Local object IDs are opaque and case-sensitive. A keyed token remains
    # stable across revisions without carrying identity across cases.
    token = kind + "_" + hmac.digest(case_key, _canonical([kind, value]), "sha256").hex()[:32]
    identity = {"type": kind, "value": value}
    if reverse.setdefault(token, identity) != identity:
        raise ValueError("Protected token collision")
    return token


def _case_key(key, client_id, case_id):
    return hmac.digest(key, _canonical([POLICY_VERSION, client_id, case_id, "tokens"]), "sha256")


def identity_fields(invoice):
    result = {"reference": invoice.reference}
    for name in ("supplier", "customer"):
        party = getattr(invoice, name)
        result[f"{name}_name"] = party.name if party else None
        result[f"{name}_fiscal_ids"] = [item.value for item in party.fiscal_ids] if party else []
    return result


def local_identity_map(invoices, *, key, case_id, client_id, revision):
    reverse = {}
    case_key = _case_key(key, client_id, case_id)
    for invoice in invoices:
        if (invoice.case_id, invoice.client_id) != (case_id, client_id):
            raise ValueError("Invoice belongs to another case")
        token = _token(case_key, reverse, "invoice", invoice.id)
        reverse[token]["revision"] = invoice.revision
        reverse[token]["fields"] = identity_fields(invoice)
    return _encrypt(key, reverse, _aad(client_id, case_id, revision))


def _values(invoice):
    yield invoice.id
    yield invoice.document_id
    yield invoice.reference
    yield from (link.id for link in invoice.evidence)
    yield from (line.description for line in invoice.lines)
    for party in (invoice.supplier, invoice.customer):
        if party is not None:
            yield party.name
            yield party.address
            yield from (identifier.value for identifier in (*party.fiscal_ids, *party.bank_ids))


def _scan(payload, values):
    # The projection is typed and drops all source free text. This final scan
    # catches retained values that collide with distinctive source identities.
    folded = _normalize(payload.decode("ascii"))
    for value in values:
        if not value:
            continue
        normalized = _normalize(value)
        if len(normalized) < 4:
            continue
        escaped = _normalize(json.dumps(normalized, ensure_ascii=True)[1:-1])
        if normalized in folded or escaped in folded:
            raise ValueError("Protected payload contains a source identifier")


def build_draft(
    invoices, *, client_id, case_id, revision, key, verified_revisions, exclusions=(), reviewed_findings=(),
):
    """Build, scan, and freeze a minimal TND task after revision verification."""
    invoices = tuple(invoices)
    if not invoices or revision < 1:
        raise ValueError("Expected a nonempty verified case and positive map revision")
    current_revisions = {(invoice.id, invoice.revision) for invoice in invoices}
    if current_revisions != set(verified_revisions) or len({invoice.id for invoice in invoices}) != len(invoices):
        raise ValueError("Expected exactly one verified revision per invoice")
    if len(key) != 32:
        raise ValueError("Expected a 256-bit key")
    case_key = _case_key(key, client_id, case_id)
    exclusions = frozenset(exclusions)
    if not exclusions.issubset(current_revisions):
        raise ValueError("Invalid excluded invoice revision")
    reverse, projected = {}, []
    invoice_tokens = {}
    for invoice in invoices:
        if not isinstance(invoice, Invoice) or (invoice.client_id, invoice.case_id) != (client_id, case_id):
            raise ValueError("Invoice belongs to another case")
        if invoice.currency != "TND" or invoice.direction not in (Direction.PURCHASE, Direction.SALE):
            raise ValueError("Unsupported invoice currency or role")
        token = _token(case_key, reverse, "invoice", invoice.id)
        invoice_tokens[(invoice.id, invoice.revision)] = token
        evidence_ids = tuple(_token(case_key, reverse, "evidence", link.id) for link in invoice.evidence)
        if not evidence_ids:
            raise ValueError("Invoice requires source evidence")
        if (invoice.id, invoice.revision) in exclusions:
            projected.append(ProtectedInvoice(token, invoice.direction, "excluded", None, ()))
            continue
        if not invoice.lines:
            raise ValueError("Invoice requires sourced lines")
        from app.accounting import invoice_totals
        protected_lines = []
        for line in invoice.lines:
            if line.vat_rate is None or not Decimal(0) <= line.vat_rate <= Decimal(100):
                raise ValueError("A valid VAT rate is required for accounting")
            totals = invoice_totals(invoice, (line,))
            protected_lines.append(ProtectedLine(_amount(totals.net), _amount(line.vat_rate),
                                                  _amount(totals.vat), _amount(totals.gross), evidence_ids))
        lines = tuple(protected_lines)
        # This task needs invoice amounts and roles. Party identities stay local.
        projected.append(ProtectedInvoice(token, invoice.direction, invoice.direction.value, None, lines))

    findings = tuple(ProtectedFinding(
        Rule(rule), Decision(decision), tuple(invoice_tokens[item] for item in revisions if item in invoice_tokens),
    ) for rule, decision, revisions in reviewed_findings)
    protected = ProtectedCase(1, (TASK,), "TND", None, tuple(projected), findings)
    body = _canonical(asdict(protected))
    _scan(body, (value for invoice in invoices for value in _values(invoice)))
    encrypted = _encrypt(key, reverse, _aad(client_id, case_id, revision))
    return PrivacyDraft(protected, encrypted, body, sha256(body).hexdigest())
