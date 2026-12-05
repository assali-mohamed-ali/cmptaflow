from decimal import Decimal
import json
from pathlib import Path
import unittest

from app.contracts import Direction, Observation
from app.ingestion import MAX_JSON_BYTES, IntakeError, ingest_json, plan_intake

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "purchase-invoice.json"


class IntakeTests(unittest.TestCase):
    def setUp(self):
        self.raw = FIXTURE.read_bytes()
        self.scope = dict(case_id="case", client_id="client", document_id="purchase")

    def test_evidence_is_scoped_and_distinguishes_zero_from_missing(self):
        invoice = ingest_json(self.raw, **self.scope)
        self.assertEqual(invoice.lines[0].discount, Decimal("0.000"))
        self.assertIsNone(invoice.supplier.address)
        evidence = {item.field: item for item in invoice.evidence}
        self.assertEqual(evidence["/lines/0/discount"].status, Observation.OBSERVED)
        self.assertEqual(evidence["/supplier/address"].status, Observation.MISSING)
        self.assertEqual(evidence["/totals/gross"].source.path, "/totals/gross")
        self.assertEqual(evidence["/totals/gross"].source.case_id, "case")

    def test_reports_missing_role_then_replans_same_case_with_replacement(self):
        purchase = ingest_json(self.raw, **self.scope)
        planning_scope = dict(case_id="case", client_id="client")
        plan = plan_intake("Review these invoices", "2026-12", (purchase,), **planning_scope)
        self.assertEqual(plan.missing_roles, (Direction.SALE,))
        with self.assertRaisesRegex(IntakeError, "sale invoice"):
            ingest_json(self.raw, expected_role=Direction.SALE, **self.scope)
        source = json.loads(self.raw)
        source["direction"] = "sale"
        sale = ingest_json(json.dumps(source).encode(), **(self.scope | {"document_id": "sale"}))
        result = plan_intake("Review these invoices", "2026-12", (purchase, sale), **planning_scope)
        self.assertEqual(result.missing_roles, ())

    def test_invalid_and_oversized_documents_fail(self):
        for raw in (b"{" * 3000, b"x" * (MAX_JSON_BYTES + 1), b'{"type":"invoice","type":"invoice"}',
                    b'{"type":"bank_statement"}'):
            with self.subTest(data=raw[:20]), self.assertRaises(IntakeError):
                ingest_json(raw, **self.scope)
        source = json.loads(self.raw)
        source["totals"]["gross"] = 119.0
        with self.assertRaises(IntakeError):
            ingest_json(json.dumps(source).encode(), **self.scope)
