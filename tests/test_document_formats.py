from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.document_formats import decode, extract, preview_page
from app.ingestion import IntakeError
from scripts.render_invoice_fixtures import generate


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
SCOPE = {"case_id": "case", "client_id": "client", "document_id": "document"}


class DocumentFormatTests(unittest.TestCase):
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
