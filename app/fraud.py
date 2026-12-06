"""Local screening and disposition rules for verified invoices."""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
import unicodedata

from app.accounting import MINOR_UNIT, compute_totals, invoice_totals
from app.contracts import Invoice


class Rule(StrEnum):
    DUPLICATE = "duplicate"
    ARITHMETIC = "arithmetic"
    VAT = "vat"
    NEAR_DUPLICATE = "near_duplicate"
    ABNORMAL_AMOUNT = "abnormal_amount"
    SUPPLIER_BEHAVIOR = "supplier_behavior"
    BANK_CHANGE = "bank_change"
    OUTSIDE_PERIOD = "outside_period"
    CREDIT_WITHOUT_ORIGIN = "credit_without_origin"
    INCOMPLETE_DATA = "incomplete_data"
    BELOW_THRESHOLD = "below_threshold"
    UNKNOWN_SUPPLIER = "unknown_supplier"
    RELATED_PARTY = "related_party"


class Decision(StrEnum):
    DISMISS = "dismiss"
    EXCLUDE = "exclude"
    CORRECT = "correct"


@dataclass(frozen=True, slots=True)
class VerifiedInvoice:
    invoice: Invoice
    document_digest: str
    supplier_key: str | None


@dataclass(frozen=True, slots=True)
class Finding:
    id: str
    rule: Rule
    risk: str
    invoices: tuple[tuple[str, int], ...]
    evidence_ids: tuple[str, ...]
    observed: str
    expected: str
    blocks_posting: bool


@dataclass(frozen=True, slots=True)
class Disposition:
    finding_id: str
    decision: Decision
    reviewer: str
    reason: str


def _revision(invoice):
    return invoice.id, invoice.revision


def _finding(rule, items, field, observed, expected, *, blocks=True, risk="high"):
    revisions = tuple(_revision(item) for item in items)
    evidence = tuple(dict.fromkeys(link.id for item in items for link in item.evidence))
    suffix = "/".join(f"{len(key)}:{key}@{revision}" for key, revision in revisions)
    return Finding(
        f"{rule}/{suffix}/{field}", rule, risk, revisions, evidence,
        str(observed), str(expected), blocks,
    )


def _reference(value):
    return "".join(
        c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum()
    )


def _duplicate_key(record):
    invoice = record.invoice
    reference = _reference(invoice.reference or "")
    if not reference or not record.supplier_key or not invoice.currency or invoice.declared.gross is None:
        return None
    return record.supplier_key, reference, invoice.currency, invoice.declared.gross


def _difference(rule, invoice, field, observed, expected):
    if observed is None or expected is None:
        return None
    if abs(observed - expected) > MINOR_UNIT:
        return _finding(rule, (invoice,), field, observed, expected)
    return None


def posting_inputs_complete(invoice):
    return bool(invoice.lines) and all(line.quantity is not None and line.unit_price is not None and
        line.vat_rate is not None and Decimal(0)<=line.vat_rate<=Decimal(100) for line in invoice.lines)


def _amount_findings(invoice):
    declared = invoice.declared
    if not posting_inputs_complete(invoice):
        yield _finding(Rule.INCOMPLETE_DATA, (invoice,), "inputs", "Données des lignes ou taux manquants", "Contrôle non réalisable", blocks=False, risk="medium")
        return
    try:
        totals = invoice_totals(invoice)
    except ValueError:
        yield _finding(Rule.ARITHMETIC, (invoice,), "sign", "Signes incohérents", "Avoir ou facture cohérents")
        return
    comparisons = [(Rule.ARITHMETIC, "net", declared.net, totals.net),
                   (Rule.ARITHMETIC, "gross", declared.gross, totals.gross),
                   (Rule.VAT, "vat", declared.vat, totals.vat)]
    if any(value is None for value in (declared.net, declared.vat, declared.gross)):
        yield _finding(Rule.INCOMPLETE_DATA, (invoice,), "totals", "Totaux déclarés manquants", "Contrôle partiel", blocks=False, risk="medium")
    # A total VAT discrepancy already summarizes the same error in a VAT breakdown.
    vat_diff = _difference(Rule.VAT, invoice, "vat", declared.vat, totals.vat)
    net_diff = _difference(Rule.ARITHMETIC, invoice, "net", declared.net, totals.net)
    gross_diff = _difference(Rule.ARITHMETIC, invoice, "gross", declared.gross, totals.gross)
    for rule, field, observed, expected in comparisons:
        finding = _difference(rule, invoice, field, observed, expected)
        if finding is not None:
            # When TTC is consistent with the declared HT and VAT, it is a consequence
            # of their discrepancy, not an independent root cause.
            if field == "gross" and (net_diff or vat_diff) and declared.net is not None and declared.vat is not None and abs(declared.gross - declared.net - declared.vat) <= MINOR_UNIT:
                continue
            yield finding
    # Preserve genuine line errors that do not already explain an invoice-total alert.
    for line in invoice.lines:
        calculated = compute_totals((line,))
        for rule, field, observed, expected, aggregate in (
            (Rule.ARITHMETIC, "net", line.net, calculated.net, net_diff),
            (Rule.ARITHMETIC, "gross", line.gross, calculated.gross, gross_diff or net_diff or vat_diff),
            (Rule.VAT, "vat", line.vat, calculated.vat, vat_diff),
        ):
            if aggregate is None:
                finding = _difference(rule, invoice, f"line/{line.id}/{field}", observed, expected)
                if finding is not None:
                    yield finding
    if declared.vat_by_rate and vat_diff is None:
        observed_rates = {item.rate: item.value for item in declared.vat_by_rate}
        expected_rates = {item.rate: item.value for item in totals.vat_by_rate}
        for rate in sorted(observed_rates.keys() & expected_rates.keys()):
            finding = _difference(Rule.VAT, invoice, f"rate/{rate}", observed_rates[rate], expected_rates[rate])
            if finding is not None:
                yield finding


def screen(records, *, client_id, case_id, history=(), period=None):
    """Screen complete current revisions and compare against same-client history."""
    current = tuple(records)
    if any((item.invoice.client_id, item.invoice.case_id) != (client_id, case_id) for item in current):
        raise ValueError("Current invoice belongs to another case")
    revisions = [_revision(item.invoice) for item in current]
    if len({key for key, _ in revisions}) != len(revisions):
        raise ValueError("Expected one current revision for each invoice")

    origin_keys = {(item.supplier_key, item.invoice.direction, _reference(item.invoice.reference or ""))
                   for item in (*current, *tuple(history)) if item.invoice.client_id == client_id
                   and item.invoice.document_type == "invoice" and item.invoice.reference}
    seen_digests = {}
    seen_keys = {}
    seen_sale_refs = {}
    for item in history:
        if item.invoice.client_id == client_id and item.invoice.case_id != case_id:
            if item.document_digest:
                seen_digests.setdefault(item.document_digest, item.invoice)
            key = _duplicate_key(item)
            if key is not None:
                seen_keys.setdefault(key, item.invoice)
            if item.invoice.direction == "sale" and item.invoice.reference:
                seen_sale_refs.setdefault(_reference(item.invoice.reference), item.invoice)

    findings = []
    for item in current:
        invoice = item.invoice
        key = _duplicate_key(item)
        prior = seen_digests.get(item.document_digest)
        match_type = "document digest"
        if prior is None and key is not None:
            prior = seen_keys.get(key)
            match_type = "supplier, reference, currency, gross"
        if prior is None and invoice.direction == "sale" and invoice.reference:
            prior = seen_sale_refs.get(_reference(invoice.reference))
            if prior is not None:
                match_type = "duplicate sales reference"
        if prior is not None:
            findings.append(_finding(
                Rule.DUPLICATE, (invoice, prior), "duplicate", match_type, "unique invoice", blocks=False,
            ))
        if item.document_digest:
            seen_digests.setdefault(item.document_digest, invoice)
        if key is not None:
            seen_keys.setdefault(key, invoice)
        if invoice.direction == "sale" and invoice.reference:
            seen_sale_refs.setdefault(_reference(invoice.reference), invoice)
        if period and invoice.issued_on and invoice.issued_on.strftime("%Y-%m") != period:
            findings.append(_finding(Rule.OUTSIDE_PERIOD, (invoice,), "date", invoice.issued_on.isoformat(), period, blocks=False, risk="medium"))
        if invoice.document_type == "credit_note" and (not invoice.origin_reference or
                (item.supplier_key, invoice.direction, _reference(invoice.origin_reference)) not in origin_keys):
            findings.append(_finding(Rule.CREDIT_WITHOUT_ORIGIN, (invoice,), "origin",
                "Aucune facture d’origine rapprochée", "Référence d’origine confirmée", blocks=False, risk="medium"))
        if invoice.document_type == "invoice" and invoice.declared.gross is not None and invoice.declared.gross < 0:
            findings.append(_finding(Rule.ARITHMETIC, (invoice,), "sign", "Facture négative", "Type avoir explicite ou correction"))
        findings.extend(_amount_findings(invoice))
    return tuple(findings)


def posting_exclusions(findings, dispositions):
    """Return excluded revisions once every finding has a valid disposition."""
    findings = tuple(findings)
    decisions = {}
    for disposition in dispositions:
        if disposition.finding_id in decisions or not disposition.reviewer.strip() or not disposition.reason.strip():
            raise ValueError("Each finding requires one reviewer and reason")
        decisions[disposition.finding_id] = disposition.decision
    if decisions.keys() != {finding.id for finding in findings}:
        raise ValueError("Every current finding needs a disposition")
    excluded = set()
    for finding in findings:
        decision = decisions[finding.id]
        if decision is Decision.CORRECT:
            raise ValueError("A correction requires verification and fresh screening")
        if decision is Decision.EXCLUDE:
            excluded.add(finding.invoices[0])
        elif decision is not Decision.DISMISS:
            raise ValueError("Unsupported disposition")
    if any(finding.blocks_posting and finding.invoices[0] not in excluded for finding in findings):
        raise ValueError("An inconsistent invoice must be corrected or excluded")
    return frozenset(excluded)
