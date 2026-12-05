from dataclasses import replace
from hashlib import sha256
import json
import unittest

from app.contracts import Direction
from app.fraud import Decision, Rule
from app.privacy import decrypt_map
from app.provider_request import (
    DESTINATION, PrivacyDecision, ReviewedFinding, freeze_openai_request,
)
from test_privacy import invoice
from test_verification import attest


class FreezeRequestTests(unittest.TestCase):
    def setUp(self):
        purchase = invoice()
        sale = replace(purchase, id="SECRET_SALE_ID", direction=Direction.SALE)
        self.invoices = (purchase, sale)
        self.approvals = tuple(map(attest, self.invoices))
        self.config = dict(
            client_id="client", case_id="case", map_revision=1, key=bytes(range(32)), model="demo-model",
            attempt=1, privacy_decision=PrivacyDecision.PASSED,
        )

    def freeze(self, findings=(), **overrides):
        return freeze_openai_request(
            self.invoices, self.approvals, findings, **(self.config | overrides),
        )

    def test_frozen_bytes_exclude_identifiers_and_include_only_reviewed_codes(self):
        finding = ReviewedFinding(Rule.DUPLICATE, Decision.EXCLUDE, (self.invoices[0].id,))
        result = self.freeze((finding,))
        self.assertEqual(result.destination, DESTINATION)
        self.assertEqual(result.digest, sha256(result.body).hexdigest())
        self.assertNotIn(b"SECRET", result.body)
        outer = json.loads(result.body)
        self.assertFalse(outer["store"])
        protected = json.loads(outer["messages"][1]["content"])
        flag = protected["findings"][0]
        self.assertEqual((flag["code"], flag["disposition"]), ("duplicate", "exclude"))
        mapping = decrypt_map(self.config["key"], result.encrypted_map, client_id="client", case_id="case", revision=1)
        self.assertEqual(mapping[flag["invoice_tokens"][0]]["value"], self.invoices[0].id)

    def test_same_case_is_stable_across_map_revisions(self):
        original = self.freeze()
        next_revision = self.freeze(map_revision=2, attempt=2)
        self.assertEqual(original.body, next_revision.body)
        self.assertEqual(original.input_manifest_digest, next_revision.input_manifest_digest)
        self.assertNotEqual(original.encrypted_map, next_revision.encrypted_map)
        self.assertNotEqual(original.digest, self.freeze(model="other-model").digest)

    def test_unresolved_privacy_and_exact_body_canary_fail_closed(self):
        for decision in (PrivacyDecision.UNRESOLVED, PrivacyDecision.FAILED):
            with self.assertRaisesRegex(ValueError, "privacy review"):
                self.freeze(privacy_decision=decision)
        with self.assertRaisesRegex(ValueError, "source identifier"):
            self.freeze(source_identifiers=("DEMO-MODEL",))
        with self.assertRaisesRegex(ValueError, "source identifier"):
            self.freeze(source_identifiers=("Analyze only",))

    def test_rejects_foreign_unresolved_and_stale_inputs(self):
        for finding in (
            ReviewedFinding(Rule.DUPLICATE, Decision.DISMISS, ("foreign",)),
            ReviewedFinding(Rule.VAT, Decision.CORRECT, (self.invoices[0].id,)),
        ):
            with self.assertRaises(ValueError):
                self.freeze((finding,))
        self.invoices = (replace(self.invoices[0], revision=2), self.invoices[1])
        with self.assertRaisesRegex(ValueError, "requires verification"):
            self.freeze()
