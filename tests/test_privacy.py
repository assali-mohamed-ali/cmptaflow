from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
import unittest

from cryptography.exceptions import InvalidTag

from app.contracts import Direction, Evidence, Identifier, Invoice, InvoiceLine, Observation, Party, Source, Totals
from app.privacy import build_draft, decrypt_map


def invoice(case="case", client="client"):
    line = InvoiceLine("line", "SECRET_DESCRIPTION", Decimal(1), Decimal(100), None, Decimal(100),
                       Decimal(19), Decimal(19), Decimal(119))
    source = Source(case, "SECRET_DOCUMENT", "json", path="/SECRET_PATH")
    evidence = Evidence("SECRET_EVIDENCE", "gross", source, Observation.OBSERVED)
    party = Party("SECRET_NAME", "SECRET_ADDRESS", (Identifier("tax", "SECRET_TAX"),),
                  (Identifier("bank", "SECRET_BANK"),))
    return Invoice(1, "SECRET_INVOICE", 1, case, client, "SECRET_DOCUMENT", Direction.PURCHASE,
                   "SECRET_REFERENCE", None, "TND", party, None, (line,),
                   Totals(Decimal(100), Decimal(19), Decimal(119)), (evidence,))


class PrivacyTests(unittest.TestCase):
    def setUp(self):
        self.key = bytes(range(32))

    def build(self, item, **overrides):
        scope = dict(client_id=item.client_id, case_id=item.case_id, revision=1, key=self.key,
                     verified_revisions={(item.id, item.revision)})
        return build_draft((item,), **(scope | overrides))

    def test_exact_body_omits_canaries_and_hash_matches(self):
        draft = self.build(invoice())
        self.assertNotIn(b"SECRET", draft.body)
        self.assertNotIn(b"SECRET", draft.encrypted_map)
        self.assertEqual(sha256(draft.body).hexdigest(), draft.digest)
        mapping = decrypt_map(self.key, draft.encrypted_map, client_id="client", case_id="case", revision=1)
        token = draft.protected.invoices[0].token
        self.assertEqual(mapping[token], {"type": "invoice", "value": "SECRET_INVOICE"})

    def test_ciphertext_is_case_client_and_revision_bound(self):
        draft = self.build(invoice())
        second = self.build(invoice("other"))
        self.assertNotEqual(draft.protected.invoices[0].token, second.protected.invoices[0].token)
        base = dict(client_id="client", case_id="case", revision=1)
        for mismatch in ({"case_id": "other"}, {"client_id": "foreign"}, {"revision": 2}):
            with self.subTest(mismatch=mismatch), self.assertRaises(InvalidTag):
                decrypt_map(self.key, draft.encrypted_map, **(base | mismatch))
        corrupted = draft.encrypted_map[:-1] + bytes([draft.encrypted_map[-1] ^ 1])
        with self.assertRaises(InvalidTag):
            decrypt_map(self.key, corrupted, **base)

    def test_missing_verification_and_wire_collisions_fail_closed(self):
        with self.assertRaises(ValueError):
            self.build(invoice(), verified_revisions=set())
        with self.assertRaises(ValueError):
            self.build(invoice(), client_id="foreign")
        with self.assertRaisesRegex(ValueError, "source identifier"):
            self.build(replace(invoice(), reference="invoice_analysis"))
