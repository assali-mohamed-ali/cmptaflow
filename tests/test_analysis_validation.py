from dataclasses import asdict
from decimal import Decimal
import json
import unittest

from app.accounting import post_invoice
from app.analysis_validation import ExpectedInvoice, validate_result
from app.contracts import Direction, Totals


class AnalysisValidationTests(unittest.TestCase):
    def setUp(self):
        purchase = Totals(Decimal("100"), Decimal("19"), Decimal("119"))
        sale = Totals(Decimal("200"), Decimal("38"), Decimal("238"))
        self.expected = (
            ExpectedInvoice("p", Direction.PURCHASE, "stock", purchase, ("ep",)),
            ExpectedInvoice("s", Direction.SALE, "sale", sale, ("es",)),
            ExpectedInvoice("d", Direction.PURCHASE, "stock", purchase, ("ed",), "duplicate"),
        )
        self.result = {
            "version": 1,
            "coverage": [
                {"invoice_token": row.token, "classification_code": row.classification_code,
                 "reason_code": row.exclusion_reason, "evidence_ids": list(row.evidence_ids)}
                for row in self.expected
            ],
            "entries": [
                asdict(posting) for row in self.expected[:2]
                for posting in post_invoice(row.token, row.direction, row.totals, row.evidence_ids)
            ],
            "summaries": [
                {"metric_code": code, "value": value, "currency": "TND",
                 "invoice_tokens": ["p", "s"], "evidence_ids": ["ep", "es"]}
                for code, value in (("total_debits", "357"), ("total_credits", "357"), ("invoice_profit", "100"))
            ],
            "interpretations": [],
            "missing_information_codes": [],
        }

    def validate(self):
        return validate_result(json.dumps(self.result).encode(), self.expected)

    def test_accepts_oracle(self):
        self.assertEqual(len(self.validate().entries), 6)

    def test_malformed_and_duplicate_keys_are_rejected(self):
        for raw in (b"{", b'{"version":1,"version":2}', b'{"extra":1}', b"[" * 3000):
            with self.subTest(raw=raw[:20]), self.assertRaises(ValueError):
                validate_result(raw, self.expected)

    def test_invented_token_missing_invoice_and_foreign_evidence_fail(self):
        coverage = self.result["coverage"]
        saved = coverage.pop()
        with self.assertRaises(ValueError):
            self.validate()
        coverage.append(saved)
        coverage[0]["invoice_token"] = "invented"
        with self.assertRaises(ValueError):
            self.validate()
        coverage[0]["invoice_token"] = "p"
        self.result["entries"][0]["evidence_ids"] = ["es"]
        with self.assertRaises(ValueError):
            self.validate()

    def test_balanced_fabricated_posting_fails(self):
        self.result["entries"][0]["debit"] = "101"
        self.result["entries"][2]["credit"] = "120"
        with self.assertRaisesRegex(ValueError, "Postings"):
            self.validate()

    def test_fabricated_profit_fails(self):
        self.result["summaries"][2]["value"] = "101"
        with self.assertRaisesRegex(ValueError, "Summary"):
            self.validate()
