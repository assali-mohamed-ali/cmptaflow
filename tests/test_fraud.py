from dataclasses import replace
from decimal import Decimal
import unittest

from app.accounting import compute_totals, post_invoice
from app.contracts import Direction, Evidence, Invoice, InvoiceLine, Observation, Source
from app.fraud import Decision, Disposition, Rule, VerifiedInvoice, posting_exclusions, screen


def record(key, case="case", client="client", *, direction=Direction.PURCHASE):
    net = Decimal("100.000") if direction == Direction.PURCHASE else Decimal("200.000")
    vat = net * Decimal(".19")
    line = InvoiceLine("line", None, Decimal(1), net, None, net, Decimal(19), vat, net + vat)
    source = Source(case, key, "json", path="/total")
    evidence = Evidence(f"e-{key}", "gross", source, Observation.OBSERVED)
    invoice = Invoice(
        1, key, 1, case, client, key, direction, f"REF-{key}", None, "TND",
        None, None, (line,), compute_totals((line,)), (evidence,),
    )
    return VerifiedInvoice(invoice, f"hash-{key}", "supplier")


class FraudTests(unittest.TestCase):
    def test_duplicate_exclusion_preserves_both_sources_and_reconciles_ledger(self):
        purchase = record("purchase")
        sale = record("sale", direction=Direction.SALE)
        duplicate = replace(record("duplicate"), document_digest=purchase.document_digest)
        records = (purchase, sale, duplicate)
        findings = screen(records, client_id="client", case_id="case")
        self.assertEqual(len(findings), 1)
        finding = findings[0]
        self.assertEqual(finding.rule, Rule.DUPLICATE)
        self.assertEqual(finding.evidence_ids, ("e-duplicate", "e-purchase"))
        with self.assertRaises(ValueError):
            posting_exclusions(findings, ())
        exclusions = posting_exclusions(
            findings, (Disposition(finding.id, Decision.EXCLUDE, "reviewer", "Duplicate copy"),)
        )
        self.assertEqual(exclusions, {("duplicate", 1)})
        entries = [
            posting for item in records if (item.invoice.id, item.invoice.revision) not in exclusions
            for posting in post_invoice(item.invoice.id, item.invoice.direction, item.invoice.declared, ())
        ]
        self.assertEqual(sum(Decimal(item.debit) for item in entries), Decimal("357.000"))
        self.assertEqual(sum(Decimal(item.credit) for item in entries), Decimal("357.000"))

    def test_history_is_client_scoped_and_reference_is_normalized(self):
        current = record("current")
        foreign = record("foreign", "history", "other")
        foreign = replace(foreign, document_digest=current.document_digest)
        historical = record("history", "history")
        historical = replace(historical, invoice=replace(historical.invoice, reference="ref.current"))
        self.assertEqual(screen((current,), client_id="client", case_id="case", history=(foreign,)), ())
        findings = screen((current,), client_id="client", case_id="case", history=(foreign, historical))
        self.assertEqual(findings[0].invoices, (("current", 1), ("history", 1)))

    def test_bad_arithmetic_and_vat_require_correction_or_exclusion(self):
        item = record("bad")
        declared = replace(item.invoice.declared, gross=Decimal("120"), vat=Decimal("20"))
        item = replace(item, invoice=replace(item.invoice, declared=declared))
        findings = screen((item,), client_id="client", case_id="case")
        self.assertEqual([finding.rule for finding in findings], [Rule.VAT])
        independent = replace(item, invoice=replace(item.invoice, declared=replace(declared,gross=Decimal("121"))))
        self.assertEqual({finding.rule for finding in screen((independent,),client_id="client",case_id="case")}, {Rule.VAT, Rule.ARITHMETIC})
        dismissed = tuple(Disposition(f.id, Decision.DISMISS, "reviewer", "Reviewed") for f in findings)
        with self.assertRaises(ValueError):
            posting_exclusions(findings, dismissed)
        self.assertEqual(
            posting_exclusions(findings, (replace(dismissed[0], decision=Decision.EXCLUDE), *dismissed[1:])),
            {("bad", 1)},
        )

    def test_foreign_and_stale_current_revisions_are_rejected(self):
        item = record("original")
        with self.assertRaises(ValueError):
            screen((item,), client_id="other", case_id="case")
        with self.assertRaises(ValueError):
            screen(
                (item, replace(item, invoice=replace(item.invoice, revision=2))),
                client_id="client", case_id="case",
            )

    def test_missing_inputs_are_nonblocking_and_outside_period_is_flagged(self):
        from datetime import date
        item = record("missing")
        line = replace(item.invoice.lines[0], vat_rate=None)
        item = replace(item, invoice=replace(item.invoice, issued_on=date(2026,1,1), lines=(line,)))
        findings = screen((item,), client_id="client", case_id="case", period="2026-02")
        self.assertEqual({f.rule for f in findings}, {Rule.OUTSIDE_PERIOD, Rule.INCOMPLETE_DATA})
        self.assertTrue(all(not f.blocks_posting for f in findings))

    def test_duplicate_sales_reference_does_not_require_identical_amount(self):
        a = record("a", direction=Direction.SALE)
        b = record("b", direction=Direction.SALE)
        b = replace(b, invoice=replace(b.invoice, reference=a.invoice.reference,
            declared=replace(b.invoice.declared, gross=Decimal("239"))))
        findings = screen((a,b), client_id="client", case_id="case")
        self.assertEqual(sum(f.rule == Rule.DUPLICATE for f in findings),1)

    def test_multiline_totals_are_not_keyed_by_line_id_across_invoices(self):
        item = record("first")
        lines = tuple(replace(item.invoice.lines[0], id=f"line-{i}") for i in range(3))
        item = replace(item, invoice=replace(item.invoice, lines=lines, declared=compute_totals(lines)))
        copy = replace(item, invoice=replace(item.invoice, id="copy"), document_digest="copy-hash")
        self.assertEqual(len(screen((item,copy),client_id="client",case_id="case")),1)

    def test_credit_note_uses_signed_totals_and_reverse_entries(self):
        from app.accounting import invoice_totals
        item = record("avoir")
        positive = item.invoice.declared
        declared = replace(positive, net=-positive.net, vat=-positive.vat, gross=-positive.gross,
                           vat_by_rate=tuple(replace(rate,value=-rate.value) for rate in positive.vat_by_rate))
        credit = replace(item, invoice=replace(item.invoice, document_type="credit_note", declared=declared))
        findings = screen((credit,),client_id="client",case_id="case")
        self.assertEqual([f.rule for f in findings],[Rule.CREDIT_WITHOUT_ORIGIN])
        entries = post_invoice("credit", Direction.PURCHASE, invoice_totals(credit.invoice), ())
        self.assertEqual(sum(Decimal(e.debit) for e in entries), Decimal("119.000"))
        self.assertEqual(next(e for e in entries if e.account_code=="401").debit, "119.000")
        origin = replace(item,invoice=replace(item.invoice, reference="ORIGINAL"))
        linked = replace(credit,invoice=replace(credit.invoice,id="credit",reference="AV-1",origin_reference="ORIGINAL"),document_digest="credit-hash")
        self.assertEqual(screen((origin,linked),client_id="client",case_id="case"),())
