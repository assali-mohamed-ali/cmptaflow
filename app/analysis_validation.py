"""Parse model output and verify it against a local accounting oracle."""

from collections import Counter
from dataclasses import dataclass, fields
from decimal import Decimal
import json
from typing import get_type_hints

from app.accounting import post_invoice
from app.contracts import (
    AnalysisResult, Coverage, Direction, FindingInterpretation, ProposedEntry,
    SummaryFact, Totals, decimal_from_wire,
)

MAX_RESPONSE_BYTES = 256 * 1024


@dataclass(frozen=True, slots=True)
class ExpectedInvoice:
    token: str
    direction: Direction
    classification_code: str
    totals: Totals
    evidence_ids: tuple[str, ...]
    exclusion_reason: str | None = None
    source_id: str | None = None


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate response field")
        result[key] = value
    return result


def _record(record_type, value):
    hints = get_type_hints(record_type)
    if type(value) is not dict or value.keys() != {field.name for field in fields(record_type)}:
        raise ValueError(f"Incorrect fields for {record_type.__name__}")
    result = {}
    for key, annotation in hints.items():
        item = value[key]
        if annotation == tuple[str, ...]:
            if type(item) is not list or any(type(entry) is not str or not entry for entry in item):
                raise ValueError(f"{key} must contain nonempty strings")
            result[key] = tuple(item)
        elif annotation == str | None and item is None:
            result[key] = None
        elif type(item) is str and item and annotation in (str, str | None):
            result[key] = item
        else:
            raise ValueError(f"Invalid field {key}")
    return record_type(**result)


def _parse(raw):
    if not isinstance(raw, bytes) or len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("Invalid model response size")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
    except (UnicodeError, RecursionError) as error:
        raise ValueError("Invalid model response encoding or nesting") from error
    if type(value) is not dict or value.keys() != {field.name for field in fields(AnalysisResult)}:
        raise ValueError("Incorrect analysis result fields")
    if type(value["version"]) is not int or value["version"] != 1:
        raise ValueError("Unsupported result version")
    groups = {
        "coverage": Coverage,
        "entries": ProposedEntry,
        "summaries": SummaryFact,
        "interpretations": FindingInterpretation,
    }
    parsed = {}
    for key, record_type in groups.items():
        if type(value[key]) is not list:
            raise ValueError(f"{key} must be a list")
        parsed[key] = tuple(_record(record_type, item) for item in value[key])
    missing = value["missing_information_codes"]
    if type(missing) is not list or any(type(code) is not str or not code for code in missing):
        raise ValueError("Invalid missing-information codes")
    return AnalysisResult(version=1, missing_information_codes=tuple(missing), **parsed)


def _check_citations(citations, allowed):
    if not citations or len(set(citations)) != len(citations) or not set(citations).issubset(allowed):
        raise ValueError("Missing, duplicate, or foreign evidence")


def _posting_key(entry):
    return (
        entry.invoice_token, entry.template_code, entry.account_code, entry.currency,
        decimal_from_wire(entry.debit), decimal_from_wire(entry.credit),
    )


def validate_result(raw, expected, *, findings=None, missing_codes=()):
    """Validate the TND demo contract against trusted, case-scoped inputs."""
    result = _parse(raw)
    expected = tuple(expected)
    invoices = {item.token: item for item in expected}
    if len(invoices) != len(expected) or Counter(item.invoice_token for item in result.coverage) != Counter(invoices.keys()):
        raise ValueError("Coverage must include each expected invoice once")
    for item in result.coverage:
        invoice = invoices[item.invoice_token]
        if (item.classification_code, item.reason_code) != (invoice.classification_code, invoice.exclusion_reason):
            raise ValueError("Classification or exclusion disagrees with reviewed inputs")
        _check_citations(item.evidence_ids, invoice.evidence_ids)

    postings = []
    included = {}
    for invoice in expected:
        if invoice.exclusion_reason is None:
            postings.extend(post_invoice(invoice.token, invoice.direction, invoice.totals, invoice.evidence_ids))
            included[invoice.token] = invoice
    if Counter(map(_posting_key, result.entries)) != Counter(map(_posting_key, postings)):
        raise ValueError("Postings disagree with the accounting policy")
    for entry in result.entries:
        _check_citations(entry.evidence_ids, invoices[entry.invoice_token].evidence_ids)

    if Counter(result.missing_information_codes) != Counter(set(missing_codes)):
        raise ValueError("Incorrect missing-information codes")
    allowed_findings = findings or {}
    if Counter(item.finding_code for item in result.interpretations) != Counter(allowed_findings.keys()):
        raise ValueError("Incorrect finding coverage")
    for finding in result.interpretations:
        code, evidence_ids = allowed_findings[finding.finding_code]
        if finding.interpretation_code != code:
            raise ValueError("Unsupported finding interpretation")
        _check_citations(finding.evidence_ids, evidence_ids)

    _check_summaries(result.summaries, included, postings)
    return result


def _check_summaries(summaries, included, postings):
    if not included:
        if summaries:
            raise ValueError("No invoices support a financial summary")
        return

    profit = sum(
        (item.totals.net if item.direction == Direction.SALE else -item.totals.net for item in included.values()),
        Decimal(0),
    )
    metrics = {
        "total_debits": sum(Decimal(entry.debit) for entry in postings),
        "total_credits": sum(Decimal(entry.credit) for entry in postings),
        "invoice_profit": profit,
    }
    if Counter(fact.metric_code for fact in summaries) != Counter(metrics.keys()):
        raise ValueError("Incorrect summary metric coverage")
    evidence = {key for invoice in included.values() for key in invoice.evidence_ids}
    for fact in summaries:
        if fact.currency != "TND" or decimal_from_wire(fact.value) != metrics[fact.metric_code]:
            raise ValueError("Summary disagrees with the accounting policy")
        if Counter(fact.invoice_tokens) != Counter(included.keys()):
            raise ValueError("Incorrect invoice coverage for summary fact")
        _check_citations(fact.evidence_ids, evidence)
