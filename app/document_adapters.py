"""Bounded local adapters for the synthetic invoice layouts."""

import csv
from dataclasses import dataclass, replace
from decimal import Decimal
from io import BytesIO, StringIO
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic
from xml.etree import ElementTree

from PIL import Image, ImageOps

from app.contracts import Invoice, Observation, Source
from app.ingestion import IntakeError, ingest_json
from app.xml_ingestion import _normalize_xml, _parse_xml

MAX_UPLOAD = 5 * 1024 * 1024
MAX_PAGES = 8
MAX_PIXELS = 12_000_000
MAX_OUTPUT = 8 * 1024 * 1024
MAX_FIELDS = 2000
PAGE_SIZE = 1800
FIELD = re.compile(r"^([a-z][a-z0-9_]*(?:\.(?:[a-z][a-z0-9_]*|[0-9]{1,3}))*)\s*:\s*(.+?)\s*$")
SAFE_LANGUAGES = re.compile(r"[a-z]{3}(?:\+[a-z]{3}){0,2}")
LIST_FIELDS = {"lines": "line", "vat_by_rate": "rate_item"}


class DependencyUnavailable(IntakeError):
    """A required local renderer or OCR engine is unavailable."""


@dataclass(frozen=True, slots=True)
class TextLine:
    text: str
    page: int
    box: tuple[Decimal, Decimal, Decimal, Decimal]
    method: str
    confidence: Decimal | None = None


@dataclass(frozen=True, slots=True)
class SourcePreview:
    media_type: str
    data: bytes


def _format(data):
    if type(data) is not bytes or not 0 < len(data) <= MAX_UPLOAD:
        raise IntakeError("Provide a source document of at most 5 MiB")
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    text = data.lstrip()
    if text.startswith(b"{"):
        return "json"
    if text.startswith(b"<"):
        return "xml"
    if data.startswith(b"PK\x03\x04") and b"xl/workbook.xml" in data:
        return "xlsx"
    raise IntakeError("Supported sources are JSON, XML, PDF, PNG, JPEG, and XLSX")


def _run(args, *, timeout=15):
    """Bound both the helper's wall time and the data accepted from stdout."""
    try:
        process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except FileNotFoundError as error:
        raise DependencyUnavailable(f"Install the local {args[0]} tool to process this source") from error
    deadline = monotonic() + timeout
    output = bytearray()
    finished = Event()
    failure = []

    def read_stdout():
        try:
            with process.stdout:
                while block := process.stdout.read1(min(65536, MAX_OUTPUT + 1 - len(output))):
                    output.extend(block)
                    if len(output) > MAX_OUTPUT:
                        failure.append("Local document output exceeded its size limit")
                        return
        except OSError:
            failure.append("The local tool could not read this document")
        finally:
            finished.set()

    # Windows selectors cannot monitor subprocess pipes.
    Thread(target=read_stdout, daemon=True).start()
    try:
        if not finished.wait(max(0, deadline - monotonic())):
            raise IntakeError("Local document processing timed out")
        if failure:
            raise IntakeError(failure[0])
        if process.wait(timeout=max(0.001, deadline - monotonic())):
            raise IntakeError("The local tool could not read this document")
        return bytes(output)
    except subprocess.TimeoutExpired as error:
        raise IntakeError("Local document processing timed out") from error
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()


def _image(data, kind):
    try:
        with Image.open(BytesIO(data), formats=[kind.upper()]) as source:
            if source.width * source.height > MAX_PIXELS or getattr(source, "n_frames", 1) != 1:
                raise IntakeError("Use a single-page image within the pixel limit")
            image = ImageOps.exif_transpose(source).convert("RGB")
    except (OSError, Image.DecompressionBombError) as error:
        raise IntakeError("The image is unreadable or too large") from error
    image.thumbnail((PAGE_SIZE, PAGE_SIZE))
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def _pdf_pages(path):
    info = _run(["pdfinfo", str(path)]).decode("utf-8", errors="replace")
    pages = re.search(r"^Pages:\s+(\d+)\s*$", info, re.MULTILINE)
    if re.search(r"^Encrypted:\s+yes\b", info, re.MULTILINE):
        raise IntakeError("Provide an unencrypted PDF")
    if pages is None or not 1 <= int(pages[1]) <= MAX_PAGES:
        raise IntakeError("Provide a PDF with one to eight pages")
    return int(pages[1])


def _render_page(path, page):
    return _run([
        "pdftocairo", "-png", "-singlefile", "-f", str(page), "-l", str(page),
        "-scale-to", str(PAGE_SIZE), str(path), "-",
    ])


def _box(children, names):
    coords = [tuple(Decimal(item.attrib[name]) for name in names) for item in children]
    return min(x[0] for x in coords), min(x[1] for x in coords), max(x[2] for x in coords), max(x[3] for x in coords)


def _pdf_text(path, count):
    markup = _run(["pdftotext", "-f", "1", "-l", str(count), "-bbox-layout", str(path), "-"])
    try:
        root = ElementTree.fromstring(markup)
        pages = []
        for page_number, page in enumerate(root.findall(".//{*}page"), 1):
            lines = []
            for line in page.findall(".//{*}line"):
                words = line.findall("{*}word")
                if words:
                    lines.append(TextLine(
                        " ".join(word.text or "" for word in words), page_number,
                        _box(words, ("xMin", "yMin", "xMax", "yMax")), "pdf_text",
                    ))
            pages.append(lines)
    except (ElementTree.ParseError, ArithmeticError, KeyError) as error:
        raise IntakeError("Could not extract PDF text coordinates") from error
    if len(pages) != count:
        raise IntakeError("Could not read all PDF pages")
    return pages


def _tesseract(image, page, languages):
    if not SAFE_LANGUAGES.fullmatch(languages):
        raise IntakeError("Supply up to three three-letter OCR language codes")
    # A private file keeps large image bytes out of process arguments.
    with TemporaryDirectory(prefix="comptaflow-ocr-") as directory:
        path = Path(directory, "page.png")
        path.write_bytes(image)
        text = _run(["tesseract", str(path), "stdout", "-l", languages, "--psm", "6", "tsv"])
    groups = {}
    try:
        for row in csv.DictReader(StringIO(text.decode("utf-8")), delimiter="\t"):
            if row["level"] != "5" or not row["text"].strip():
                continue
            index = tuple(row[key] for key in ("block_num", "par_num", "line_num"))
            groups.setdefault(index, []).append(row)
        for words in groups.values():
            left = min(int(row["left"]) for row in words)
            top = min(int(row["top"]) for row in words)
            right = max(int(row["left"]) + int(row["width"]) for row in words)
            bottom = max(int(row["top"]) + int(row["height"]) for row in words)
            confidence = min(Decimal(row["conf"]) for row in words) / 100
            if not 0 <= confidence <= 1:
                raise ValueError("Invalid OCR confidence")
            yield TextLine(" ".join(row["text"] for row in words), page,
                           tuple(map(Decimal, (left, top, right, bottom))), "ocr", confidence)
    except (KeyError, TypeError, ValueError, ArithmeticError) as error:
        raise IntakeError("OCR returned unreadable field coordinates") from error


def _set_field(document, key, value):
    parts = key.split(".")
    if len(parts) > 5:
        raise IntakeError("Invoice field path is too deep")
    cursor = document
    for part, following in zip(parts, parts[1:]):
        new = [] if following.isdecimal() else {}
        if isinstance(cursor, dict) and not part.isdecimal():
            stored = cursor.setdefault(part, new)
        elif isinstance(cursor, list) and part.isdecimal() and int(part) <= len(cursor):
            index = int(part)
            if index == len(cursor):
                cursor.append(new)
            stored = cursor[index]
        else:
            raise IntakeError("Invalid invoice field path")
        if type(stored) is not type(new):
            raise IntakeError("Conflicting invoice field paths")
        cursor = stored
    final = parts[-1]
    if not isinstance(cursor, dict) or final.isdecimal() or final in cursor:
        raise IntakeError("Repeated or invalid invoice field")
    cursor[final] = value


def _text_document(lines):
    document, origins = {}, {}
    for line in lines:
        match = FIELD.fullmatch(line.text.strip())
        if match is None:
            continue
        key, value = match.groups()
        if len(origins) >= MAX_FIELDS:
            raise IntakeError("Too many invoice fields")
        _set_field(document, key, value)
        origins["/" + key.replace(".", "/")] = line
    if document.get("type") != "invoice":
        raise IntakeError("Replace this source with an invoice in the supported labelled layout")
    return document, origins


def _xml_document(root):
    if root.attrib != {"version": "1"}:
        raise IntakeError("Expected the supported invoice XML profile, version 1")
    origins = {"/type": "/invoice"}

    def convert(node, json_path, xml_path, depth):
        if depth > 5 or len(origins) >= MAX_FIELDS or (node.attrib and node is not root):
            raise IntakeError("Unsupported XML structure")
        if (node.tail and node.tail.strip()) or (len(node) and node.text and node.text.strip()):
            raise IntakeError("Mixed XML content is unsupported")
        origins[json_path] = xml_path
        if node.tag in LIST_FIELDS:
            values = []
            for index, child in enumerate(node):
                if child.tag != LIST_FIELDS[node.tag]:
                    raise IntakeError("Unsupported XML list entry")
                values.append(convert(child, f"{json_path}/{index}", f"{xml_path}/{child.tag}[{index + 1}]", depth + 1))
            return values
        if not len(node) and node is not root:
            return (node.text or "").strip() or None
        children = {}
        for child in node:
            if child.tag in children:
                raise IntakeError("Repeated XML invoice field")
            children[child.tag] = convert(child, f"{json_path}/{child.tag}", f"{xml_path}/{child.tag}", depth + 1)
        return children

    document = convert(root, "", "/invoice", 0)
    if "type" in document:
        raise IntakeError("Document type is defined by the XML root")
    return {"type": "invoice", **document}, origins


def _xml_path(path, origins):
    parent, suffix = path, ""
    while parent not in origins:
        parent, field = parent.rsplit("/", 1)
        suffix = f"/{field}{suffix}"
    return origins[parent] + suffix


def _remap(invoice, kind, origins):
    evidence = []
    for item in invoice.evidence:
        path = item.source.path
        origin = origins.get(path)
        if kind == "xml":
            source = Source(invoice.case_id, invoice.document_id, "xml", path=_xml_path(path, origins))
            evidence.append(replace(item, source=source))
        elif origin is not None:
            source = Source(invoice.case_id, invoice.document_id, origin.method, page=origin.page, box=origin.box)
            status = Observation.UNCERTAIN if origin.confidence is not None and origin.confidence < Decimal(".85") else item.status
            evidence.append(replace(item, source=source, status=status, confidence=origin.confidence))
        else:
            evidence.append(replace(item, source=Source(invoice.case_id, invoice.document_id, kind, page=1)))
    return replace(invoice, evidence=tuple(evidence))


def ingest_document(data, *, case_id, client_id, document_id, expected_role=None, languages="eng"):
    """Dispatch supported documents to the existing invoice review contract."""
    kind = _format(data)
    scope = dict(case_id=case_id, client_id=client_id, document_id=document_id, expected_role=expected_role)
    if kind == "json":
        return ingest_json(data, **scope)
    if kind == "xml":
        root = _parse_xml(data)
        if root.tag != "invoice":
            return _normalize_xml(root, **scope)
        if b"<!" in data:
            raise IntakeError("XML declarations for entities, DTDs, and markup sections are unsupported")
        document, origins = _xml_document(root)
    elif kind == "pdf":
        lines = []
        with TemporaryDirectory(prefix="comptaflow-pdf-") as directory:
            path = Path(directory, "source.pdf")
            path.write_bytes(data)
            for page, extracted in enumerate(_pdf_text(path, _pdf_pages(path)), 1):
                lines.extend(extracted or _tesseract(_render_page(path, page), page, languages))
        document, origins = _text_document(lines)
    else:
        document, origins = _text_document(_tesseract(_image(data, kind), 1, languages))
    invoice = ingest_json(json.dumps(document).encode(), **scope)
    return _remap(invoice, kind, origins)


def source_preview(data, *, page=1):
    """Generate a safe image or plain-text source preview for the review UI."""
    kind = _format(data)
    if type(page) is not int or page < 1 or (kind != "pdf" and page != 1):
        raise IntakeError("Invalid preview page")
    if kind == "pdf":
        with TemporaryDirectory(prefix="comptaflow-preview-") as directory:
            path = Path(directory, "source.pdf")
            path.write_bytes(data)
            if page > _pdf_pages(path):
                raise IntakeError("Invalid preview page")
            return SourcePreview("image/png", _render_page(path, page))
    if kind in ("png", "jpeg"):
        return SourcePreview("image/png", _image(data, kind))
    try:
        data.decode("utf-8")
    except UnicodeError as error:
        raise IntakeError("Text preview requires UTF-8") from error
    return SourcePreview("text/plain; charset=utf-8", data)
