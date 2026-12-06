from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
import unittest

from app.contracts import Identifier, Party
from app.fraud_history import screen_history
from test_fraud import record


def dated(key, offset, *, case="case", client="client", gross="119", reference=None, bank=None):
    item = record(key, case, client)
    party = Party("Synthetic Supplier", bank_ids=(Identifier("account", bank),)) if bank else None
    return replace(
        item,
        invoice=replace(
            item.invoice, issued_on=date(2026, 12, 1) + timedelta(days=offset),
            declared=replace(item.invoice.declared, gross=Decimal(gross)),
            reference=reference or item.invoice.reference, supplier=party,
        ),
    )


class HistoryTests(unittest.TestCase):
    def test_near_duplicate_uses_reference_date_and_minor_unit(self):
        current = dated("cur", 0, reference="PURCHASE-2026-0091")
        near = dated("old", -7, case="old", reference="PURCHASE-2026-0092", gross="119.001")
        result = screen_history((current,), (near,), client_id="client", case_id="case")
        finding = result.findings[0]
        self.assertEqual(finding.rule, "near_duplicate")
        self.assertEqual(finding.evidence_ids, ("e-cur", "e-old"))
        outside = replace(near, invoice=replace(near.invoice, issued_on=date(2026, 11, 23)))
        result = screen_history((current,), (outside,), client_id="client", case_id="case")
        self.assertEqual(result.findings, ())

    def test_abnormal_amount_and_behavior_have_evidence_and_correct_samples(self):
        historical = tuple(dated(f"past-{i}", -i, case="archive") for i in range(1, 11))
        today = (dated("large", 0, gross="400"), dated("second", 0), dated("third", 0))
        result = screen_history(today, historical, client_id="client", case_id="case")
        abnormal = [f for f in result.findings if f.rule == "abnormal_amount"]
        self.assertEqual(len(abnormal), 1)
        self.assertIn("n=10", abnormal[0].expected)
        self.assertEqual(sum(f.rule == "supplier_behavior" for f in result.findings), 3)

    def test_bank_comparison_ignores_other_clients_and_future_records(self):
        current = dated("current", 0, bank="CURRENT-SYNTHETIC")
        earlier = dated("earlier", -3, case="archive", bank="PREVIOUS-SYNTHETIC")
        foreign = dated("foreign", -1, client="other", case="other", bank="CURRENT-SYNTHETIC")
        future = dated("future", 1, case="archive", bank="CURRENT-SYNTHETIC")
        result = screen_history((current,), (earlier, foreign, future), client_id="client", case_id="case")
        bank = next(f for f in result.findings if f.rule == "bank_change")
        self.assertEqual(bank.evidence_ids, ("e-current", "e-earlier"))
        self.assertNotIn("SYNTHETIC", bank.observed)
        self.assertIn((("current", 1), "abnormal_amount"), result.insufficient_history)

    def test_near_duplicate_current_batch_across_dates_once(self):
        a = dated("first",0,reference="FAC-2026-015")
        b = dated("second",2,reference="FAC-2026-015-BIS")
        result = screen_history((a,b),(),client_id="client",case_id="case")
        self.assertEqual(sum(f.rule == "near_duplicate" for f in result.findings),1)

    def test_imported_history_and_explicit_policy_drive_screening(self):
        import json
        from app.reference_history import load, policy_findings
        from app.contracts import Identifier, Party
        history={"schema":"comptaflow-reference-v1","records":[
            {"reference":f"OLD-{i}","issued_on":f"2026-11-{i:02}","direction":"purchase","gross":"100",
             "supplier":{"name":"Synthetic Supplier","bank_account":"OLD-ACCOUNT"}}
            for i in range(1,6)],"policy":{"review_threshold":"1000","approved_suppliers":["Other Supplier"]}}
        records,policy=load(json.dumps(history).encode(),case_id="case",client_id="client")
        current=dated("new",0,gross="990",bank="NEW-ACCOUNT")
        result=screen_history((current,),records,client_id="client",case_id="case")
        self.assertTrue({"abnormal_amount","bank_change"}.issubset({f.rule for f in result.findings}))
        self.assertEqual({f.rule for f in policy_findings((current,),policy)},{"below_threshold","unknown_supplier"})
