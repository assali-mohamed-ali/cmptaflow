"""History-based signals using only earlier verified invoices for the same client."""

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from difflib import SequenceMatcher
from statistics import median

from app.accounting import MINOR_UNIT
from app.fraud import Finding, Rule, _reference, _revision


@dataclass(frozen=True, slots=True)
class HistoryResult:
    findings: tuple[Finding, ...]
    insufficient_history: tuple[tuple[tuple[str, int], str], ...]


def _finding(code, current, prior, observed, expected):
    invoices = (current.invoice, *(item.invoice for item in prior))
    return Finding(
        f"{code}/{len(current.invoice.id)}:{current.invoice.id}@{current.invoice.revision}",
        code, "medium", tuple(map(_revision, invoices)),
        tuple(dict.fromkeys(link.id for invoice in invoices for link in invoice.evidence)),
        str(observed), str(expected), False,
    )


def _bank(item):
    supplier = item.invoice.supplier
    if supplier is None:
        return frozenset()
    return frozenset(
        (identifier.kind, normalized)
        for identifier in supplier.bank_ids
        if (normalized := _reference(identifier.value))
    )


def _same_supplier(left, right):
    if left.supplier_key and left.supplier_key==right.supplier_key:
        return True
    a,b=left.invoice.supplier,right.invoice.supplier
    if not a or not b:
        return False
    af={_reference(item.value) for item in a.fiscal_ids if item.value}
    bf={_reference(item.value) for item in b.fiscal_ids if item.value}
    if af and bf:
        return bool(af & bf)
    return bool(a.name and b.name and _reference(a.name)==_reference(b.name))


def _near_duplicate(current, history):
    invoice = current.invoice
    ref = _reference(invoice.reference or "")
    if not ref or invoice.declared.gross is None:
        return None
    for item in history:
        other = item.invoice
        old = _reference(other.reference or "")
        if not old or old == ref or other.declared.gross is None:
            continue
        # Sorting makes the standard-library similarity measure symmetric.
        first, second = sorted((ref, old))
        similarity = SequenceMatcher(None, first, second, autojunk=False).ratio()
        days = abs((invoice.issued_on - other.issued_on).days)
        difference = abs(invoice.declared.gross - other.declared.gross)
        suffix_match = ref.removesuffix("bis") == old or old.removesuffix("bis") == ref
        if days <= 7 and difference <= max(MINOR_UNIT, abs(other.declared.gross) * Decimal(".01")) and (similarity >= .85 or suffix_match):
            return _finding(
                Rule.NEAR_DUPLICATE, current, (item,),
                f"days={days}, gross delta={difference}, reference similarity={similarity:.1%}",
                "Distinct source invoices",
            )
    return None


def screen_history(records, history, *, client_id, case_id):
    current = tuple(records)
    if any((row.invoice.client_id, row.invoice.case_id) != (client_id, case_id) for row in current):
        raise ValueError("Current invoice belongs to another case")
    history = sorted(
        (row for row in history if row.invoice.client_id == client_id and row.invoice.case_id != case_id
         and row.invoice.issued_on is not None),
        key=lambda row: (row.invoice.issued_on, row.invoice.revision, row.invoice.id), reverse=True,
    )
    findings = []
    insufficient = []
    for row in current:
        invoice = row.invoice
        supported = (Rule.NEAR_DUPLICATE, Rule.ABNORMAL_AMOUNT, Rule.SUPPLIER_BEHAVIOR, Rule.BANK_CHANGE)
        if not row.supplier_key or invoice.issued_on is None:
            insufficient.extend((_revision(invoice), code) for code in supported)
            continue
        supplier_history = {}
        for item in history:
            candidate = item.invoice
            if _same_supplier(item,row) and candidate.issued_on < invoice.issued_on:
                supplier_history.setdefault(candidate.id, item)
        earlier = tuple(supplier_history.values())
        comparable = tuple(
            item for item in earlier if item.invoice.currency == invoice.currency
            and item.invoice.direction == invoice.direction
        )
        # Compare current peers once in stable ingestion order, including adjacent dates.
        position = next(i for i, item in enumerate(current) if item.invoice.id == invoice.id)
        same_day_peers = tuple(
            item for item in current[:position] if _same_supplier(item,row)
            and item.invoice.issued_on is not None and abs((item.invoice.issued_on - invoice.issued_on).days) <= 7
            and item.invoice.currency == invoice.currency and item.invoice.direction == invoice.direction
        )
        near = _near_duplicate(row, (*comparable, *same_day_peers))
        if near:
            findings.append(near)
        elif not comparable and not same_day_peers:
            insufficient.append((_revision(invoice), Rule.NEAR_DUPLICATE))

        gross_history = tuple(item for item in comparable if item.invoice.declared.gross is not None and item.invoice.declared.gross>0)
        baseline = median([item.invoice.declared.gross for item in gross_history]) if len(gross_history) >= 5 else None
        gross = invoice.declared.gross
        if baseline is None or baseline <= 0 or gross is None:
            insufficient.append((_revision(invoice), Rule.ABNORMAL_AMOUNT))
        elif gross > Decimal(3) * baseline:
            findings.append(_finding(
                Rule.ABNORMAL_AMOUNT, row, gross_history, gross,
                f"at most 3 × median {baseline} (n={len(gross_history)})",
            ))

        daily = Counter(item.invoice.issued_on for item in earlier)
        today = {
            item.invoice.id: item for item in current
            if item.invoice.issued_on == invoice.issued_on and _same_supplier(item,row)
        }
        if len(daily) < 10:
            insufficient.append((_revision(invoice), Rule.SUPPLIER_BEHAVIOR))
        elif max(daily.values()) <= 1 and len(today) >= 3:
            supporting = tuple(item for key, item in today.items() if key != invoice.id)
            findings.append(_finding(
                Rule.SUPPLIER_BEHAVIOR, row, (*supporting, *earlier),
                f"{len(today)} invoices on {invoice.issued_on}", f"one per day across {len(daily)} prior active days",
            ))

        bank = _bank(row)
        prior_with_bank = next((item for item in earlier if _bank(item)), None)
        if not bank or prior_with_bank is None:
            insufficient.append((_revision(invoice), Rule.BANK_CHANGE))
        elif bank != _bank(prior_with_bank):
            findings.append(_finding(
                Rule.BANK_CHANGE, row, (prior_with_bank,), "Verified account changed", "Matches most recent account",
            ))
    return HistoryResult(tuple(findings), tuple(insufficient))
