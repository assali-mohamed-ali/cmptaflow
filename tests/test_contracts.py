Failed to create stream fd: Operation not permitted
Failed to create stream fd: Operation not permitted
Failed to create stream fd: Operation not permitted
from dataclasses import replace
from decimal import Decimal
import json
from pathlib import Path
import unittest

from app.accounting import compute_totals, post_invoice
from app.contracts import (
    Direction, Evidence, Invoice, InvoiceLine, Observation, Source, Totals, decimal_from_wire
)


class ContractTests(unittest.TestCase):
    def test_wire_decimal_requires_a_finite_string(self):
        self.assertEqual(str(decimal_from_wire("0.000")), "0.000")
        for value in (None, 1, 0.1, "NaN", "Infinity", "invalid"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                decimal_from_wire(value)

    def test_null_and_zero_are_distinct_and_evidence_is_scoped(self):
        source = Source("case", "doc", "json", path="/gross")
        evidence = Evidence("e1", "gross", source, Observation.OBSERVED)
        invoice = Invoice(
            1, "i1", 1, "case", "client", "doc", Direction.SALE, None, None, "TND",
            None, None, (), Totals(None, None, Decimal("0.000")), (evidence,)
        )
        self.assertIsNone(invoice.declared.net)
        self.assertEqual(invoice.declared.gross, Decimal(0))
        with self.assertRaises(ValueError):
            replace(invoice, case_id="other")
        with self.assertRaises(ValueError):
            Source("case", "doc", "json")

    def test_rounds_each_line_before_summing(self):
        line = InvoiceLine("item", None, Decimal(1), Decimal("0.0025"), None, None, Decimal(19), None, None)
        totals = compute_totals((line, replace(line, id="second")))
        self.assertEqual(totals.net, Decimal("0.006"))
        self.assertEqual(totals.vat, Decimal("0.002"))
        self.assertEqual(totals.gross, Decimal("0.008"))
        with self.assertRaises(ValueError):
            compute_totals((replace(line, vat_rate=None),))

    def test_oracle_reconciles_and_excludes_the_duplicate(self):
        fixture = Path(__file__).resolve().parents[1] / "fixtures" / "ledger-oracle.json"
        oracle = json.loads(fixture.read_text())
        entries = []
        for row in oracle["invoices"]:
            if row["disposition"] == "post":
                totals = Totals(*(decimal_from_wire(row[key]) for key in ("net", "vat", "gross")))
                entries.extend(post_invoice(row["id"], Direction(row["direction"]), totals, ("e1",)))
        self.assertEqual(
            [[entry.invoice_token, entry.account_code, entry.debit, entry.credit] for entry in entries],
            oracle["expected_postings"],
        )
        self.assertEqual(sum(Decimal(entry.debit) for entry in entries), Decimal(oracle["expected_debits"]))
        self.assertEqual(sum(Decimal(entry.credit) for entry in entries), Decimal(oracle["expected_credits"]))
        result = sum(
            Decimal(entry.credit) - Decimal(entry.debit)
            for entry in entries if entry.account_code in {"607", "707"}
        )
        self.assertEqual(result, Decimal(oracle["expected_profit"]))
