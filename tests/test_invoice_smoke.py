"""Exercise the implemented components together with synthetic documents."""

from dataclasses import asdict
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import unittest

from app.accounting import post_invoice
from app.analysis_validation import ExpectedInvoice, validate_result
from app.contracts import Direction
from app.fraud import Decision, Disposition, Rule, VerifiedInvoice, posting_exclusions, screen
from app.ingestion import ingest_json, plan_intake
from app.privacy import decrypt_map
from app.provider_request import PrivacyDecision, ReviewedFinding, freeze_openai_request
from app.verification import approve, correct, invoice_digest
from test_ingestion import FIXTURE


class InvoiceSmokeTest(unittest.TestCase):
    def test_verified_json_case_freezes_and_reconciles(self):
        oracle = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "ledger-oracle.json").read_text())
        scope = dict(client_id="synthetic-client", case_id="synthetic-case")
        purchase_data = FIXTURE.read_bytes()
        purchase = ingest_json(purchase_data, document_id="DOC-SYN-001", **scope)
        duplicate = ingest_json(purchase_data, document_id="DOC-SYN-002", **scope)
        intake = plan_intake("Analyze invoices", "2026-12", (purchase, duplicate), **scope)
        self.assertEqual(intake.missing_roles, (Direction.SALE,))

        sale_source = json.loads(purchase_data)
        sale_source.update(direction="sale", reference="SYNTHETIC-SALE-01")
        sale_source["lines"][0].update(unit_price="200.000", net="200.000", vat="38.000", gross="230.000")
        sale_source["totals"].update(net="200.000", vat="38.000", gross="238.000")
        sale_source["totals"]["vat_by_rate"][0]["value"] = "38.000"
        sale_data = json.dumps(sale_source).encode()
        sale = ingest_json(sale_data, document_id="DOC-SYN-003", **scope)
        sale = correct(
            sale, expected_revision=1, field="/lines/0/gross", value="238.000",
            actor="synthetic-reviewer", reason="Checked the declared total against the fixture",
        )
        self.assertEqual(sale.corrections[0].original, "230.000")
        invoices = (purchase, sale, duplicate)
        self.assertEqual(plan_intake("Analyze invoices", "2026-12", invoices, **scope).missing_roles, ())
        approvals = tuple(
            approve(invoice, expected_revision=invoice.revision, expected_digest=invoice_digest(invoice),
                    reviewer="synthetic-reviewer")
            for invoice in invoices
        )
        findings = screen((
            VerifiedInvoice(purchase, sha256(purchase_data).hexdigest(), "synthetic-supplier"),
            VerifiedInvoice(sale, sha256(sale_data).hexdigest(), "synthetic-supplier"),
            VerifiedInvoice(duplicate, sha256(purchase_data).hexdigest(), "synthetic-supplier"),
        ), **scope)
        self.assertEqual([finding.rule for finding in findings], [Rule.DUPLICATE])
        finding = findings[0]
        disposition = Disposition(finding.id, Decision.EXCLUDE, "synthetic-reviewer", "Duplicate source")
        excluded = posting_exclusions(findings, (disposition,))
        self.assertEqual(excluded, {(duplicate.id, duplicate.revision)})

        key = bytes(range(32))
        frozen = freeze_openai_request(
            invoices, approvals,
            (ReviewedFinding(finding.rule, disposition.decision, tuple(invoice_id for invoice_id, _ in finding.invoices)),),
            **scope, map_revision=1, key=key, model="synthetic-offline-model", attempt=1,
            privacy_decision=PrivacyDecision.PASSED,
        )
        self.assertEqual(frozen.digest, sha256(frozen.body).hexdigest())
        for canary in (b"DEMO-FISCAL-PURCHASE", b"Synthetic Paper Supplier", b"SYNTHETIC-SALE-01"):
            self.assertNotIn(canary, frozen.body)
        protected = json.loads(json.loads(frozen.body)["messages"][1]["content"])
        mapping = decrypt_map(key, frozen.encrypted_map, **scope, revision=1)
        source_by_id = {item.id: item for item in invoices}
        expected = []
        for item in protected["invoices"]:
            source = source_by_id[mapping[item["token"]]["value"]]
            evidence = tuple(item["lines"][0]["evidence_ids"])
            self.assertTrue({mapping[token]["value"] for token in evidence} <= {link.id for link in source.evidence})
            reason = "duplicate" if (source.id, source.revision) in excluded else None
            expected.append(ExpectedInvoice(item["token"], source.direction, item["category_code"],
                                            source.declared, evidence, reason))

        posted = [item for item in expected if item.exclusion_reason is None]
        entries = [
            entry for item in posted
            for entry in post_invoice(item.token, item.direction, item.totals, item.evidence_ids)
        ]
        metrics = {
            "total_debits": oracle["expected_debits"],
            "total_credits": oracle["expected_credits"],
            "invoice_profit": oracle["expected_profit"],
        }
        evidence = next(item.evidence_ids[0] for item in expected if item.exclusion_reason == "duplicate")
        response = {
            "version": 1,
            "coverage": [
                {"invoice_token": item.token, "classification_code": item.classification_code,
                 "reason_code": item.exclusion_reason, "evidence_ids": item.evidence_ids}
                for item in expected
            ],
            "entries": [asdict(entry) for entry in entries],
            "summaries": [
                {"metric_code": code, "value": value, "currency": "TND",
                 "invoice_tokens": [item.token for item in posted],
                 "evidence_ids": [item.evidence_ids[0] for item in posted]}
                for code, value in metrics.items()
            ],
            "interpretations": [
                {"finding_code": "duplicate", "interpretation_code": "exclude", "evidence_ids": [evidence]}
            ],
            "missing_information_codes": [],
        }
        validated = validate_result(
            json.dumps(response).encode(), expected, findings={"duplicate": ("exclude", (evidence,))},
        )
        self.assertEqual(len(validated.entries), 6)
        self.assertEqual(sum(Decimal(entry.debit) for entry in validated.entries), Decimal("357.000"))
        self.assertEqual(sum(Decimal(entry.credit) for entry in validated.entries), Decimal("357.000"))
        response["entries"][0]["debit"] = "1000"
        with self.assertRaisesRegex(ValueError, "Postings"):
            validate_result(json.dumps(response).encode(), expected)
