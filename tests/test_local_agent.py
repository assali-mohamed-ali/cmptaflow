from dataclasses import replace
from decimal import Decimal
from pathlib import Path
import unittest
from unittest.mock import patch

from app.contracts import Observation, Source
from app.ingestion import ingest_json
from app.local_agent import plan, propose


class LocalAgentTests(unittest.TestCase):
    def setUp(self):
        source = Path(__file__).resolve().parents[1] / "fixtures" / "purchase-invoice.json"
        raw = ingest_json(source.read_bytes(), case_id="case", client_id="client", document_id="doc")
        box = tuple(map(Decimal, (".1", ".2", ".3", ".4")))
        self.invoice = replace(raw, evidence=tuple(
            replace(link, source=Source("case", "doc", "ocr", page=1, box=box), status=Observation.UNCERTAIN)
            if link.field == "/totals/gross" else link for link in raw.evidence
        ))
        self.source = {"rows": [{"text": "Total gross: 119.000", "page": 1, "box": [str(item) for item in box]}]}

    def test_plan_requests_missing_role_and_uses_local_default(self):
        result = plan("Review invoice", "2026-12", (self.invoice,), case_id="case", client_id="client")
        self.assertEqual(result.intake.missing_roles, ("sale",))
        self.assertEqual(result.suggested_mode, "local")
        self.assertIn("approve_analysis", result.steps)

    def test_candidate_requires_exact_visible_value_and_does_not_edit(self):
        with patch("app.model_dispatch.send", return_value=b'{"value":"120.000"}'):
            self.assertIsNone(propose(self.invoice, self.source, "/totals/gross"))
        with patch("app.model_dispatch.send", return_value=b'{"value":"119.000"}') as transport:
            candidate = propose(self.invoice, self.source, "/totals/gross")
            self.assertEqual(transport.call_args.args[0], "local")
            self.assertTrue(candidate.requires_review)
            self.assertEqual(candidate.field, "/totals/gross")
            self.assertEqual(candidate.evidence_id, next(e.id for e in self.invoice.evidence if e.field == candidate.field))
        self.assertEqual(self.invoice.revision, 1)
