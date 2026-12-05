from dataclasses import replace
from decimal import Decimal
import json
import unittest

from app.contracts import Observation
from app.ingestion import ingest_json
from app.verification import approve, correct, invoice_digest, require_verified
from test_ingestion import FIXTURE


def attest(invoice):
    return approve(
        invoice, expected_revision=invoice.revision, expected_digest=invoice_digest(invoice), reviewer="accountant",
    )


class VerificationTests(unittest.TestCase):
    def setUp(self):
        source = json.loads(FIXTURE.read_bytes())
        self.scope = dict(case_id="case", client_id="client")
        self.purchase = ingest_json(FIXTURE.read_bytes(), document_id="purchase", **self.scope)
        source["direction"] = "sale"
        self.sale = ingest_json(json.dumps(source).encode(), document_id="sale", **self.scope)

    def test_correction_retains_source_and_original_amount(self):
        revised = correct(
            self.purchase, expected_revision=1, field="/lines/0/gross", value="119.001",
            actor="accountant", reason="Checked scan against source",
        )
        self.assertEqual(self.purchase.lines[0].gross, Decimal("119.000"))
        self.assertEqual(revised.lines[0].gross, Decimal("119.001"))
        self.assertEqual(revised.revision, 2)
        self.assertEqual(revised.corrections[0].original, "119.000")
        link = next(e for e in revised.evidence if e.field == "/lines/0/gross")
        original = next(e for e in self.purchase.evidence if e.field == link.field)
        self.assertEqual(link.source, original.source)
        self.assertEqual(link.status, Observation.CORRECTED)

    def test_stale_approvals_and_partial_batches_fail(self):
        sale_approval = attest(self.sale)
        with self.assertRaises(ValueError):
            require_verified((self.purchase, self.sale), (sale_approval,), **self.scope)
        revised = correct(
            self.purchase, expected_revision=1, field="/totals/gross", value="119.001",
            actor="accountant", reason="Read original invoice",
        )
        with self.assertRaises(ValueError):
            require_verified((revised, self.sale), (attest(self.purchase), sale_approval), **self.scope)
        self.assertEqual(
            require_verified((revised, self.sale), (attest(revised), sale_approval), **self.scope),
            {(revised.id, 2), (self.sale.id, 1)},
        )

    def test_same_revision_with_changed_content_is_not_approved(self):
        changed = replace(self.purchase, reference="ALTERED")
        with self.assertRaises(ValueError):
            approve(changed, expected_revision=1, expected_digest=invoice_digest(self.purchase), reviewer="accountant")
