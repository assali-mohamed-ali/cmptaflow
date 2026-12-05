from decimal import Decimal
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

from app import document_adapters as adapters
from app.contracts import Direction, Observation
from app.ingestion import IntakeError
from test_ingestion import FIXTURE

XML_FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "purchase-invoice.xml"
POPPLER = all(shutil.which(tool) for tool in ("pdfinfo", "pdftotext", "pdftocairo"))


def labels(value, prefix=""):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from labels(item, f"{prefix}.{key}" if prefix else key)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from labels(item, f"{prefix}.{index}")
    else:
        yield f"{prefix}: {value}"


def text_pdf(lines):
    commands = ["BT /F1 10 Tf 36 750 Td 16 TL"]
    for line in lines:
        commands.append(f"({line}) Tj T*")
    stream = " ".join((*commands, "ET")).encode("ascii")
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream",
    )
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(output)
    output.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    output.extend("".join(f"{offset:010} 00000 n \n" for offset in offsets[1:]).encode())
    output.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(output)


def raster(lines, format_name, *, font=None):
    out = BytesIO()
    with Image.new("RGB", (1450, 1650) if font else (720, 1050), "white") as image:
        draw = ImageDraw.Draw(image)
        for index, line in enumerate(lines):
            draw.text((26, 26 + index * (45 if font else 24)), line, fill="black", font=font, font_size=17)
        image.save(out, format=format_name)
    return out.getvalue()


def tsv(lines):
    header = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
    rows = []
    for index, line in enumerate(lines, 1):
        confidence = 78 if line.startswith("totals.gross") else 98
        for word_index, word in enumerate(line.split(), 1):
            rows.append(f"5\t1\t1\t1\t{index}\t{word_index}\t{word_index * 20}\t{index * 24}\t20\t14\t{confidence}\t{word}")
    return (header + "\n".join(rows)).encode()


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.scope = dict(case_id="synthetic-case", client_id="synthetic-client", document_id="DOC-ID")
        self.raw = FIXTURE.read_bytes()
        self.lines = tuple(labels(json.loads(self.raw)))
        self.invoice = adapters.ingest_document(self.raw, **self.scope)

    def ingest(self, data):
        return adapters.ingest_document(data, **self.scope)

    def same_facts(self, invoice):
        self.assertEqual(
            (invoice.direction, invoice.reference, invoice.issued_on, invoice.currency, invoice.supplier,
             invoice.customer, invoice.lines, invoice.declared),
            (self.invoice.direction, self.invoice.reference, self.invoice.issued_on, self.invoice.currency,
             self.invoice.supplier, self.invoice.customer, self.invoice.lines, self.invoice.declared),
        )

    def test_xml_matches_json_with_xml_paths(self):
        source = XML_FIXTURE.read_bytes()
        invoice = self.ingest(source)
        self.same_facts(invoice)
        line = next(item for item in invoice.evidence if item.field == "/lines/0/net")
        self.assertEqual(line.source.path, "/invoice/lines/line[1]/net")
        self.assertEqual(line.source.method, "xml")
        self.assertEqual(adapters.source_preview(source).media_type, "text/plain; charset=utf-8")

    def test_ubl_and_cii_use_the_document_entry_point(self):
        for filename, namespace in (("ubl-invoice.xml", "ubl"), ("cii-invoice.xml", "cii")):
            with self.subTest(filename=filename):
                data = XML_FIXTURE.with_name(filename).read_bytes()
                invoice = adapters.ingest_document(data, expected_role=Direction.PURCHASE, **self.scope)
                self.assertEqual(invoice.declared.gross, Decimal("3784.200"))
                reference = next(item for item in invoice.evidence if item.field == "/reference")
                self.assertTrue(reference.source.path.startswith(f"{namespace}:"))

    @unittest.skipUnless(POPPLER, "Poppler tools unavailable")
    def test_real_text_pdf_and_preview(self):
        source = text_pdf(self.lines)
        invoice = self.ingest(source)
        self.same_facts(invoice)
        total = next(item for item in invoice.evidence if item.field == "/totals/gross")
        self.assertEqual((total.source.method, total.source.page), ("pdf_text", 1))
        self.assertIsNotNone(total.source.box)
        self.assertTrue(adapters.source_preview(source).data.startswith(b"\x89PNG"))
        with self.assertRaises(IntakeError):
            adapters.source_preview(source, page=2)

    def test_png_jpeg_and_scanned_pdf_with_ocr_output_fixture(self):
        formats = ["PNG", "JPEG"] + (["PDF"] if POPPLER else [])
        original_run = adapters._run

        def run(args, **options):
            if args[0] == "tesseract":
                self.assertTrue(Path(args[1]).read_bytes().startswith(b"\x89PNG"))
                return tsv(self.lines)
            return original_run(args, **options)

        for format_name in formats:
            with self.subTest(format=format_name), patch.object(adapters, "_run", side_effect=run):
                source = raster(self.lines, format_name)
                invoice = self.ingest(source)
                self.same_facts(invoice)
                field = next(item for item in invoice.evidence if item.field == "/totals/gross")
                self.assertEqual((field.source.method, field.source.page), ("ocr", 1))
                self.assertEqual(field.status, Observation.UNCERTAIN)
                self.assertEqual(field.confidence, Decimal(".78"))
                self.assertTrue(adapters.source_preview(source).data.startswith(b"\x89PNG"))

    def test_live_ocr_recovers_gross_with_source_coordinates(self):
        if not shutil.which("tesseract") or not POPPLER:
            if os.environ.get("COMPTAFLOW_REQUIRE_LIVE_OCR") == "1":
                self.fail("Live OCR requires Tesseract and Poppler")
            self.skipTest("Install Tesseract and Poppler to run live OCR")
        font_name = "cour.ttf" if os.name == "nt" else "DejaVuSansMono.ttf"
        font = ImageFont.truetype(font_name, 30)
        rows = (
            "type: invoice",
            "direction: purchase",
            "currency: TND",
            "lines.0.net: 100.000",
            "lines.0.vat: 19.000",
            "lines.0.gross: 119.000",
            "totals.gross: 119.000",
        )
        for kind in ("PNG", "JPEG", "PDF"):
            with self.subTest(kind=kind):
                invoice = self.ingest(raster(rows, kind, font=font))
                self.assertEqual(invoice.declared.gross, Decimal("119.000"))
                self.assertEqual(invoice.lines[0].gross, Decimal("119.000"))
                field = next(item for item in invoice.evidence if item.field == "/totals/gross")
                self.assertEqual(field.source.method, "ocr")
                self.assertIsNotNone(field.source.box)

    def test_invalid_oversized_wrong_role_and_unrecognized_layout(self):
        sources = (
            b"plain text",
            b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e "value">]><invoice version="1">&e;</invoice>',
            b'<invoice version="2"/>',
            b'<invoice version="1"><direction>sale</direction><direction>sale</direction></invoice>',
            b"{" + b" " * adapters.MAX_UPLOAD,
            b"\x89PNG\r\n\x1a\ninvalid",
        )
        for source in sources:
            with self.subTest(source=source[:32]), self.assertRaises(IntakeError):
                self.ingest(source)
        with self.assertRaisesRegex(IntakeError, "sale invoice"):
            adapters.ingest_document(XML_FIXTURE.read_bytes(), expected_role=Direction.SALE, **self.scope)
        if POPPLER:
            with self.assertRaisesRegex(IntakeError, "supported labelled layout"):
                self.ingest(text_pdf(("This is a bank statement",)))

    def test_helper_timeout_and_output_limit(self):
        with self.assertRaisesRegex(IntakeError, "timed out"):
            adapters._run([sys.executable, "-c", "import time; time.sleep(3)"], timeout=.03)
        with patch.object(adapters, "MAX_OUTPUT", 20), self.assertRaisesRegex(IntakeError, "size limit"):
            adapters._run([sys.executable, "-c", "print('x' * 100)"])

    def test_missing_ocr_engine_is_reported(self):
        with patch.object(adapters.subprocess, "Popen", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(adapters.DependencyUnavailable, "tesseract"):
                self.ingest(raster(self.lines, "PNG"))
