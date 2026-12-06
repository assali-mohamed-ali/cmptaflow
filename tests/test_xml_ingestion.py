from decimal import Decimal
from pathlib import Path
import re
import unittest

from app.contracts import Direction, Observation, VatTotal
from app.ingestion import IntakeError
from app.verification import correct
from app.xml_ingestion import MAX_XML_BYTES, ingest_xml

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
UBL = "ubl-invoice.xml"
CII = "cii-invoice.xml"


def raw(name):
    return (FIXTURES / name).read_bytes()


def scope(**overrides):
    values = dict(
        case_id="case", client_id="client", document_id="xml-invoice",
        expected_role=Direction.PURCHASE,
    )
    values.update(overrides)
    return values


def business(invoice):
    """The normalized values both profiles must agree on."""

    return (
        invoice.direction,
        invoice.reference,
        invoice.issued_on,
        invoice.currency,
        invoice.supplier,
        invoice.customer,
        tuple(
            (
                line.id, line.description, line.quantity, line.unit_price, line.discount,
                line.net, line.vat_rate, line.vat, line.gross,
            )
            for line in invoice.lines
        ),
        (
            invoice.declared.net,
            invoice.declared.vat,
            invoice.declared.gross,
            tuple((row.rate, row.value) for row in invoice.declared.vat_by_rate),
        ),
    )


class XmlProfileTests(unittest.TestCase):
    def test_profiles_normalize_to_equivalent_records(self):
        ubl = ingest_xml(raw(UBL), **scope(document_id="ubl"))
        cii = ingest_xml(raw(CII), **scope(document_id="cii"))

        self.assertEqual(business(ubl), business(cii))
        self.assertEqual(ubl.reference, "DEMO-XML-2026-001")
        self.assertEqual(ubl.currency, "TND")
        self.assertEqual(ubl.lines[0].gross, Decimal("3570.000"))
        self.assertEqual(ubl.lines[1].discount, Decimal("20.000"))
        self.assertEqual(ubl.lines[1].gross, Decimal("214.200"))
        self.assertEqual(ubl.declared.gross, Decimal("3784.200"))
        self.assertEqual(ubl.declared.vat_by_rate, (VatTotal(Decimal("19"), Decimal("604.200")),))

    def test_evidence_keeps_profile_specific_source_pointers(self):
        ubl = ingest_xml(raw(UBL), **scope(document_id="ubl"))
        cii = ingest_xml(raw(CII), **scope(document_id="cii"))
        ubl_paths = {item.field: item.source.path for item in ubl.evidence}
        cii_paths = {item.field: item.source.path for item in cii.evidence}

        self.assertEqual(ubl_paths["/reference"], "ubl:Invoice/cbc:ID")
        self.assertEqual(cii_paths["/reference"], "cii:CrossIndustryInvoice/rsm:ExchangedDocument/ram:ID")
        self.assertEqual(
            ubl_paths["/lines/1/net"],
            "ubl:Invoice/cac:InvoiceLine[2]/cbc:LineExtensionAmount",
        )
        self.assertEqual(
            cii_paths["/lines/1/net"],
            "cii:CrossIndustryInvoice/rsm:SupplyChainTradeTransaction/"
            "ram:IncludedSupplyChainTradeLineItem[2]/ram:SpecifiedLineTradeSettlement/"
            "ram:SpecifiedTradeSettlementLineMonetarySummation/ram:LineTotalAmount",
        )
        self.assertEqual(ubl_paths["/supplier/name"], "ubl:Invoice/cac:AccountingSupplierParty/"
                                                      "cac:Party/cac:PartyName/cbc:Name")
        self.assertEqual(cii_paths["/supplier/name"], "cii:CrossIndustryInvoice/"
                                                      "rsm:SupplyChainTradeTransaction/"
                                                      "ram:ApplicableHeaderTradeAgreement/"
                                                      "ram:SellerTradeParty/ram:Name")
        evidence = {item.field: item for item in ubl.evidence}
        self.assertEqual(evidence["/supplier/bank_account"].status, Observation.MISSING)
        self.assertEqual(evidence["/lines/0/gross"].status, Observation.OBSERVED)

    def test_evidence_is_scoped_and_unique(self):
        for name in (UBL, CII):
            with self.subTest(profile=name):
                invoice = ingest_xml(raw(name), **scope(document_id=name))
                self.assertEqual(len({item.id for item in invoice.evidence}), len(invoice.evidence))
                for item in invoice.evidence:
                    self.assertEqual((item.source.case_id, item.source.document_id), ("case", name))
                    self.assertEqual(item.source.method, "xml")
                    self.assertTrue(item.source.path.startswith(
                        "ubl:" if name == UBL else "cii:",
                    ))

    def test_malformed_profiles_are_rejected(self):
        ubl = raw(UBL)
        cii = raw(CII)
        ubl_without_lines = ubl.replace(b"<cac:InvoiceLine>", b"<cac:OtherLine>").replace(
            b"</cac:InvoiceLine>", b"</cac:OtherLine>",
        )
        cii_without_lines = cii.replace(
            b"<ram:IncludedSupplyChainTradeLineItem>", b"<ram:OtherLineItem>",
        ).replace(b"</ram:IncludedSupplyChainTradeLineItem>", b"</ram:OtherLineItem>")
        cases = [
            ("ubl", "missing reference", ubl.replace(b"<cbc:ID>DEMO-XML-2026-001</cbc:ID>", b"")),
            ("cii", "missing reference", cii.replace(b"<ram:ID>DEMO-XML-2026-001</ram:ID>", b"")),
            ("ubl", "invalid date", ubl.replace(b"2026-12-01", b"2026-13-01")),
            ("cii", "invalid date", cii.replace(b">20261201<", b">20261301<")),
            ("cii", "unsupported date format", cii.replace(b'format="102"', b'format="203"')),
            ("ubl", "invalid amount", ubl.replace(b">1500.000<", b">1500,000<")),
            ("cii", "invalid amount", cii.replace(b">1500.000<", b">1500,000<")),
            ("ubl", "unsupported currency",
             ubl.replace(b"<cbc:DocumentCurrencyCode>TND</cbc:DocumentCurrencyCode>",
                         b"<cbc:DocumentCurrencyCode>EUR</cbc:DocumentCurrencyCode>")),
            ("cii", "unsupported currency",
             cii.replace(b"<ram:InvoiceCurrencyCode>TND</ram:InvoiceCurrencyCode>",
                         b"<ram:InvoiceCurrencyCode>EUR</ram:InvoiceCurrencyCode>")),
            ("ubl", "blank party name",
             ubl.replace(b"<cbc:Name>Synthetic Consulting Supplier</cbc:Name>",
                         b"<cbc:Name>   </cbc:Name>")),
            ("cii", "blank party name",
             cii.replace(b"<ram:Name>Synthetic Consulting Supplier</ram:Name>",
                         b"<ram:Name>   </ram:Name>")),
            ("ubl", "missing lines", ubl_without_lines),
            ("cii", "missing lines", cii_without_lines),
            ("cii", "line without a VAT tax",
             cii.replace(b"<ram:TypeCode>VAT</ram:TypeCode>", b"<ram:TypeCode>STAMP</ram:TypeCode>")),
            ("ubl", "missing gross total",
             ubl.replace(b'<cbc:TaxInclusiveAmount currencyID="TND">3784.200</cbc:TaxInclusiveAmount>', b"")),
            ("cii", "missing gross total", cii.replace(b"<ram:GrandTotalAmount>3784.200</ram:GrandTotalAmount>", b"")),
        ]
        for profile, label, document in cases:
            with self.subTest(profile=profile, case=label):
                self.assertNotEqual(document, raw(UBL if profile == "ubl" else CII))
                with self.assertRaises(IntakeError):
                    ingest_xml(document, **scope())

    def test_rejects_unsafe_or_unsupported_documents(self):
        ubl = raw(UBL)
        dtd = (
            b'<!DOCTYPE Invoice [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
            b'<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2">&xxe;</Invoice>'
        )
        deep = (
            b'<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2">'
            + b"<a>" * 80 + b"</a>" * 80 + b"</Invoice>"
        )
        unsupported = ubl.replace(
            b'xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"',
            b'xmlns="urn:example:invoice"',
        )
        cases = {
            "json document": b'{"type":"invoice"}',
            "malformed xml": b"<Invoice",
            "unknown profile": unsupported,
            "dtd and entity": dtd,
            "deep nesting": deep,
            "oversized": b"<Invoice>" + b"x" * MAX_XML_BYTES,
        }
        for label, document in cases.items():
            with self.subTest(case=label), self.assertRaises(IntakeError):
                ingest_xml(document, **scope())

    def test_evidence_anchors_support_reviewer_corrections(self):
        for name in (UBL, CII):
            with self.subTest(profile=name):
                invoice = ingest_xml(raw(name), **scope(document_id=name))
                revised = correct(
                    invoice, expected_revision=1, field="/lines/0/net", value="2999.000",
                    actor="reviewer", reason="Synthetic XML correction",
                )
                self.assertEqual(revised.lines[0].net, Decimal("2999.000"))
                self.assertTrue(any(
                    item.field == "/lines/0/net" and item.status == Observation.CORRECTED
                    for item in revised.evidence
                ))

    def test_rejects_more_than_the_line_limit(self):
        ubl = raw(UBL).replace(b"\r\n", b"\n")
        block = re.search(rb"  <cac:InvoiceLine>.*?</cac:InvoiceLine>\n", ubl, re.DOTALL).group(0)
        base = re.sub(rb"  <cac:InvoiceLine>.*?</cac:InvoiceLine>\n", b"", ubl, flags=re.DOTALL)
        document = base.replace(b"</Invoice>", block * 201 + b"</Invoice>")
        with self.assertRaisesRegex(IntakeError, "between one and 200"):
            ingest_xml(document, **scope())

    def test_the_upload_slot_supplies_direction(self):
        for expected_role, wanted in ((Direction.SALE, Direction.SALE), ("sale", Direction.SALE)):
            with self.subTest(expected_role=expected_role):
                self.assertEqual(
                    ingest_xml(raw(CII), **scope(expected_role=expected_role)).direction,
                    wanted,
                )
        with self.assertRaisesRegex(IntakeError, "purchase or sale"):
            ingest_xml(raw(UBL), **scope(expected_role=None))


if __name__ == "__main__":
    unittest.main()
