from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.document_formats import _extract_rows, decode, extract, preview_page, visible_value
from app.ingestion import IntakeError
from scripts.render_invoice_fixtures import generate


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
SCOPE = {"case_id": "case", "client_id": "client", "document_id": "document"}


class DocumentFormatTests(unittest.TestCase):
    def test_numeric_separators_and_ambiguous_digit_scripts(self):
        for amount in ("12 345,678", "12.345,678", "12,345.678", "١٢٬٣٤٥٫٦٧٨"):
            self.assertEqual(visible_value("/totals/net", amount), "12345.678")
        self.assertIsNone(visible_value("/totals/vat", "١19,6٠٠"))

    def test_tunisian_labels_and_numbered_lines_keep_source_evidence(self):
        texts = (
            "نوع: شراء", "العملة: دينار تونسي", "التاريخ: ٢٠٢٦-١٢-٠١",
            "رقم الفاتورة: SYNTHETIC-TN", "المعرف الجبائي للمورد: DEMO-TAX-001",
            "Ligne 1 ht: ٤٠٫٠٠٠", "Ligne 1 tva: ٧٫٦٠٠", "Ligne 1 ttc: ٤٧٫٦٠٠",
            "Ligne 2 ht: 60,000", "Ligne 2 tva: 11,400", "Ligne 2 ttc: 71,400",
            "المجموع دون الأداء: ١٠٠٫٠٠٠", "الأداء على القيمة المضافة: ١٩٫٠٠٠",
            "المجموع مع الأداء: ١١٩٫٠٠٠",
        )
        rows = [{"text": text, "page": 1, "method": "ocr", "box": ["0.1", "0.2", "0.3", "0.4"],
                 "confidence": ".91"} for text in texts]
        invoice = decode(_extract_rows(rows), **SCOPE, expected_role="purchase")
        self.assertEqual(str(invoice.issued_on), "2026-12-01")
        self.assertEqual(invoice.declared.gross, Decimal("119.000"))
        self.assertEqual([line.net for line in invoice.lines], [Decimal("40"), Decimal("60")])
        self.assertEqual(invoice.supplier.fiscal_ids[0].value, "DEMO-TAX-001")
        anchor = next(entry for entry in invoice.evidence if entry.field == "/lines/1/vat")
        self.assertEqual((anchor.source.page, anchor.confidence), (1, Decimal(".91")))

    def test_two_xml_profiles_have_explicit_roles_and_paths(self):
        for filename, role, total in (
            ("purchase-invoice-cf.xml", "purchase", "119.000"),
            ("sale-invoice-ubl.xml", "sale", "238.000"),
        ):
            with self.subTest(filename=filename):
                source = extract((FIXTURES / filename).read_bytes(), "xml")
                invoice = decode(source, **SCOPE, expected_role=role)
                self.assertEqual(invoice.declared.gross, Decimal(total))
                gross = next(link for link in invoice.evidence if link.field == "/totals/gross")
                self.assertEqual(gross.source.method, "xml")
                self.assertTrue(gross.source.path.startswith("/"))
                with self.assertRaises(IntakeError):
                    decode(source, **SCOPE, expected_role="sale" if role == "purchase" else "purchase")

    def test_input_size_and_unsupported_xml_are_rejected(self):
        for body in (b"<!DOCTYPE Invoice><Invoice/>", b"<Invoice/>", b"x" * (1024 * 1024 + 1)):
            with self.subTest(prefix=body[:25]), self.assertRaises(IntakeError):
                extract(body, "xml")

    def test_native_pdf_has_page_box_and_preview(self):
        with TemporaryDirectory() as directory:
            target = Path(directory)
            generate(target)
            body = (target / "native-purchase.pdf").read_bytes()
            invoice = decode(extract(body, "pdf"), **SCOPE, expected_role="purchase")
            source = next(link.source for link in invoice.evidence if link.field == "/totals/gross")
            self.assertEqual((source.method, source.page), ("pdf", 1))
            self.assertTrue(all(Decimal(0) <= coordinate <= Decimal(1) for coordinate in source.box))
            self.assertTrue(preview_page(body, "pdf", 1).startswith(b"\x89PNG"))

    def test_french_xlsx_three_lines_declared_totals_preserved(self):
        from io import BytesIO
        from openpyxl import Workbook
        from app.document_formats import ingest_document
        book=Workbook()
        sheet=book.active
        for row in (
            ["Société Alpha SARL MEDITEX DISTRIBUTION SARL"],
            ["Facture N° FAC-2026-001"],["Date émission: 2026-12-01"],["Devise TND"],
            ["Désignation","Qté","PU HT","TVA","Total HT"],
            ["Article A",1,1000,.19,1000],
            ["Article B",1,1010,.19,1010],
            ["Article C",1,260,.19,260],
            ["Total HT",2270],["Total TVA",431.3],["Total TTC",2702]
        ):
            sheet.append(row)
        for row in (6,7,8):
            sheet.cell(row,4).number_format="0%"
        data=BytesIO()
        book.save(data)
        invoice,_=ingest_document(data.getvalue(),"xlsx",**SCOPE,expected_role="purchase")
        self.assertEqual(len(invoice.lines),3)
        self.assertEqual(sum(line.net for line in invoice.lines),Decimal("2270"))
        self.assertEqual(invoice.declared.gross,Decimal("2702"))
        self.assertEqual(invoice.supplier.name,"Société Alpha SARL")
        self.assertEqual(invoice.customer.name,"MEDITEX DISTRIBUTION SARL")
        self.assertTrue(any(e.source.method=="xlsx" and e.source.path for e in invoice.evidence))
