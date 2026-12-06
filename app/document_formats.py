"""Bounded demo document adapters with local source anchors."""

from collections import defaultdict
import csv
from dataclasses import replace
from datetime import date
from decimal import Decimal
from io import BytesIO, StringIO
import json
import os
import re
import subprocess
import unicodedata
from xml.etree.ElementTree import ParseError

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from PIL import Image, ImageOps, UnidentifiedImageError
import pymupdf

from app import arabic_amounts, document_adapters, french_intake
from app.contracts import Observation, Source
from app.ingestion import IntakeError, MAX_JSON_BYTES, MAX_LINES, ingest_json


MAX_DOCUMENT_BYTES = 5 * 1024 * 1024
MAX_PAGES = 6
MAX_PIXELS = 10_000_000
XML_DEMO = "{urn:comptaflow:invoice:1}Invoice"
XML_UBL = "{urn:oasis:names:specification:ubl:schema:xsd:Invoice-2}Invoice"
NS = {
    "d": "urn:comptaflow:invoice:1",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
}
LINE_FIELDS = ("description", "quantity", "unit_price", "discount", "net", "vat_rate", "vat", "gross")
AMOUNTS = ("net", "vat", "gross")
LABELS = {
    "/direction": ("role", "document", "نوع"),
    "/reference": ("reference", "facture", "رقم الفاتورة"),
    "/issued_on": ("date", "emission", "التاريخ"),
    "/currency": ("currency", "devise", "العملة"),
    "/supplier/name": ("supplier", "fournisseur", "المورد"),
    "/customer/name": ("customer", "client", "الحريف", "العميل"),
    "/supplier/fiscal_id": ("supplier fiscal id", "identifiant fiscal fournisseur", "matricule fiscal fournisseur", "المعرف الجبائي للمورد"),
    "/customer/fiscal_id": ("customer fiscal id", "identifiant fiscal client", "matricule fiscal client", "المعرف الجبائي للحريف"),
    "/lines/0/description": ("description", "article"),
    "/lines/0/quantity": ("quantity", "quantite"),
    "/lines/0/unit_price": ("unit price", "prix unitaire"),
    "/lines/0/discount": ("discount", "remise"),
    "/lines/0/net": ("line net", "ligne ht"),
    "/lines/0/vat_rate": ("vat rate", "taux tva"),
    "/lines/0/vat": ("line vat", "ligne tva"),
    "/lines/0/gross": ("line gross", "ligne ttc"),
    "/totals/net": ("total net", "total ht", "المجموع دون الاداء"),
    "/totals/vat": ("total vat", "total tva", "الاداء على القيمة المضافة"),
    "/totals/gross": ("total gross", "total ttc", "المجموع مع الاداء"),
}
MONEY_FIELDS = {f"/lines/0/{field}" for field in LINE_FIELDS[1:]} | {f"/totals/{field}" for field in AMOUNTS}
ARABIC_NUMERALS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫", "01234567890123456789.")


def _put(items, field, value):
    parts = field.lstrip("/").split("/")
    path = items
    for part in parts[:-1]:
        if part == "lines":
            path = path["lines"]
        elif isinstance(path, list):
            index = int(part)
            while len(path) <= index:
                path.append({})
            path = path[index]
        else:
            path = path.setdefault(part, {})
    path[parts[-1]] = value


def _find(node, path):
    hits = node.findall(path, NS)
    if len(hits) > 1:
        raise IntakeError("A mapped XML field occurs more than once")
    return hits[0] if hits else None


def _extract_xml(body):
    if len(body) > MAX_JSON_BYTES:
        raise IntakeError("XML documents must be at most 1 MiB")
    try:
        root = ElementTree.fromstring(body, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (ParseError, DefusedXmlException, ValueError) as error:
        raise IntakeError("Use a valid XML invoice without DTDs or entities") from error
    items = {"type": "invoice", "lines": []}
    anchors = {}

    def mapped(node, field, path, parent=""):
        element = _find(node, path)
        if element is not None and element.text and element.text.strip():
            currency = element.attrib.get("currencyID")
            if currency is not None and currency != "TND":
                raise IntakeError("XML amount currency must be TND")
            _put(items, field, element.text.strip())
            anchors[field] = {"path": parent + "/" + path}

    if root.tag == XML_DEMO:
        for field in ("direction", "reference", "issued_on", "currency"):
            mapped(root, f"/{field}", f"d:{field}")
        for key in ("supplier", "customer"):
            for field in ("name", "address", "fiscal_id", "bank_account"):
                mapped(root, f"/{key}/{field}", f"d:{key}/d:{field}")
        for index, line in enumerate(root.findall("d:lines/d:line", NS)):
            for field in LINE_FIELDS:
                mapped(line, f"/lines/{index}/{field}", f"d:{field}", f"/d:lines/d:line[{index + 1}]")
        for field in AMOUNTS:
            mapped(root, f"/totals/{field}", f"d:totals/d:{field}")
    elif root.tag == XML_UBL:
        profile = _find(root, "cbc:ProfileID")
        direction = {"comptaflow-demo-purchase": "purchase", "comptaflow-demo-sale": "sale"}
        if profile is None or profile.text not in direction:
            raise IntakeError("Choose a supported ComptaFlow UBL demo profile")
        _put(items, "/direction", direction[profile.text])
        anchors["/direction"] = {"path": "/cbc:ProfileID"}
        for field, path in {
            "/reference": "cbc:ID", "/issued_on": "cbc:IssueDate", "/currency": "cbc:DocumentCurrencyCode",
            "/supplier/name": "cac:AccountingSupplierParty/cac:Party/cac:PartyName/cbc:Name",
            "/customer/name": "cac:AccountingCustomerParty/cac:Party/cac:PartyName/cbc:Name",
            "/totals/net": "cac:LegalMonetaryTotal/cbc:TaxExclusiveAmount",
            "/totals/vat": "cac:TaxTotal/cbc:TaxAmount",
            "/totals/gross": "cac:LegalMonetaryTotal/cbc:TaxInclusiveAmount",
        }.items():
            mapped(root, field, path)
        lines = root.findall("cac:InvoiceLine", NS)
        for index, line in enumerate(lines):
            for field, path in {
                "description": "cac:Item/cbc:Name", "quantity": "cbc:InvoicedQuantity",
                "unit_price": "cac:Price/cbc:PriceAmount", "net": "cbc:LineExtensionAmount",
                "vat_rate": "cac:Item/cac:ClassifiedTaxCategory/cbc:Percent", "vat": "cac:TaxTotal/cbc:TaxAmount",
            }.items():
                mapped(line, f"/lines/{index}/{field}", path, f"/cac:InvoiceLine[{index + 1}]")
        if len(lines) == 1:
            mapped(root, "/lines/0/gross", "cac:LegalMonetaryTotal/cbc:TaxInclusiveAmount")
    else:
        raise IntakeError("Unsupported XML invoice profile")
    rates = root.findall("d:totals/d:tax", NS) if root.tag == XML_DEMO else root.findall("cac:TaxTotal/cac:TaxSubtotal", NS)
    for index, row in enumerate(rates):
        group_path = "/d:totals/d:tax" if root.tag == XML_DEMO else "/cac:TaxTotal/cac:TaxSubtotal"
        prefix = f"{group_path}[{index + 1}]"
        fields = ("d:rate", "d:value") if root.tag == XML_DEMO else ("cac:TaxCategory/cbc:Percent", "cbc:TaxAmount")
        tax = items.setdefault("totals", {}).setdefault("vat_by_rate", [])
        tax.append({})
        for key, path in zip(("rate", "value"), fields):
            element = _find(row, path)
            if element is None or not element.text or element.attrib.get("currencyID", "TND") != "TND":
                raise IntakeError("Invalid XML VAT breakdown")
            tax[-1][key] = element.text.strip()
            anchors[f"/totals/vat_by_rate/{index}/{key}"] = {"path": f"{prefix}/{path}"}
    if items.get("currency") != "TND":
        raise IntakeError("The XML document must explicitly declare TND")
    return {"method": "xml", "data": items, "anchors": anchors, "source": {"method": "xml", "mapped_fields": anchors, "values": items}}


def _box(coordinates, width, height):
    return [f"{max(0, min(1, value / scale)):.6f}" for value, scale in zip(coordinates, (width, height, width, height))]


def _rows(words, width, height, page, method):
    rows = []
    for group in words.values():
        text = " ".join(item[4] for item in group)
        coordinates = (
            min(item[0] for item in group), min(item[1] for item in group),
            max(item[2] for item in group), max(item[3] for item in group),
        )
        confidence = min(item[5] for item in group)
        rows.append({
            "text": text[:1024], "page": page, "method": method, "box": _box(coordinates, width, height),
            "confidence": confidence if method == "ocr" else None,
        })
    return rows


def _ocr(png, width, height, page, *, segmentation=6):
    executable = os.environ.get("TESSERACT_CMD") or "tesseract"
    try:
        result = subprocess.run(
            [executable, "stdin", "stdout", "-l", "fra+ara", "--psm", str(segmentation), "tsv"],
            input=png, capture_output=True, timeout=18, check=True,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise IntakeError("Tesseract could not read the document with the configured language packs") from error
    words = defaultdict(list)
    try:
        for row in csv.DictReader(StringIO(result.stdout.decode("utf-8")), delimiter="\t"):
            if row["level"] != "5" or not row["text"].strip():
                continue
            left, top, w, h = (int(row[key]) for key in ("left", "top", "width", "height"))
            score = max(0, min(100, float(row["conf"])))
            group = tuple(row[key] for key in ("block_num", "par_num", "line_num"))
            words[group].append((left, top, left + w, top + h, row["text"].strip(), f"{score / 100:.3f}"))
    except (KeyError, TypeError, ValueError, UnicodeError) as error:
        raise IntakeError("The OCR engine produced unreadable source metadata") from error
    # Inspect the bounded amount token only. Keep the original row coordinates and
    # confidence so a recovered number remains subject to expert verification.
    candidates = []
    for group in words.values():
        field, raw = row_parts(" ".join(item[4] for item in group))
        if field in ("/totals/net", "/totals/vat", "/totals/gross") and raw == group[0][4] and float(group[0][5]) < .75:
            candidates.append(group)
    originals = {}
    if candidates:
        with Image.open(BytesIO(png)) as image:
            for group in candidates[:3]:
                x, y, right, bottom, _, confidence = group[0]
                amount = arabic_amounts.read_amount(image.crop((max(0,x-2), max(0,y-2), right+2, bottom+2)))
                if amount:
                    originals[id(group)] = " ".join(word[4] for word in group)
                    group[0] = (x, y, right, bottom, amount, confidence)
    rows = _rows(words, width, height, page, "ocr")
    for group, row in zip(words.values(), rows, strict=True):
        if id(group) in originals:
            row["original_ocr"] = originals[id(group)]
            row["recognizer"] = "local-arabic-glyphs"
    return rows


def _image_page(body):
    try:
        with Image.open(BytesIO(body)) as image:
            if image.format not in ("PNG", "JPEG") or image.width * image.height > MAX_PIXELS:
                raise IntakeError("Upload a JPEG or PNG image of at most 10 megapixels")
            sanitized = ImageOps.exif_transpose(image).convert("RGB")
            output = BytesIO()
            sanitized.save(output, format="PNG")
            return output.getvalue(), sanitized.width, sanitized.height
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as error:
        raise IntakeError("The image could not be decoded") from error


def _recognized(rows):
    fields = {row_parts(row["text"])[0] for row in rows}
    core = sum(field in fields for field in ("/currency", "/direction", "/totals/gross"))
    return core, len(fields - {None})


def _ocr_quality(rows):
    """Rank local OCR candidates by source coverage, never by balanced amounts."""
    fields = {row_parts(row["text"])[0] for row in rows}
    normalized = [french_intake.normalize(row["text"]) for row in rows]
    labels = {key for text in normalized if (key := french_intake._total_key(text))}
    confidence = [Decimal(row["confidence"]) for row in rows if row.get("confidence") is not None]
    mean = sum(confidence, Decimal(0)) / len(confidence) if confidence else Decimal(0)
    return len(fields - {None}) + len(labels), len(labels), mean


def _recover_ocr(png, width, height, page, first, trace=None):
    quality = _ocr_quality(first)
    if _recognized(first) >= (3, 5) and quality[1] >= 3 and quality[2] >= Decimal(".80"):
        return first
    with Image.open(BytesIO(png)) as image:
        improved = ImageOps.autocontrast(ImageOps.grayscale(image), cutoff=1)
        buffer = BytesIO()
        improved.save(buffer, format="PNG")
    best = first
    for segmentation in (6, 11):
        if trace is not None:
            trace.append({"tool": f"ocr_contrast_psm{segmentation}", "status": "started"})
        try:
            retry = _ocr(buffer.getvalue(), width, height, page, segmentation=segmentation)
        except IntakeError:
            if trace is not None:
                trace.append({"tool": f"ocr_contrast_psm{segmentation}", "status": "rejected"})
            continue
        if trace is not None:
            trace.append({"tool": f"ocr_contrast_psm{segmentation}", "status": "completed"})
        if _ocr_quality(retry) > _ocr_quality(best):
            best = retry
    return best


def _open_pdf(body):
    try:
        return pymupdf.open(stream=body, filetype="pdf")
    except (ValueError, RuntimeError) as error:
        raise IntakeError("The PDF could not be decoded") from error


def _pdf_rows(body, trace=None):
    rows = []
    with _open_pdf(body) as pdf:
        if not pdf.is_pdf or pdf.needs_pass or not 1 <= len(pdf) <= MAX_PAGES:
            raise IntakeError("Use an unencrypted PDF of at most six pages")
        for index, page in enumerate(pdf, 1):
            width, height = page.rect.width, page.rect.height
            if not 1 <= width <= 1600 or not 1 <= height <= 1600:
                raise IntakeError("PDF page dimensions are outside the demo limits")
            words = defaultdict(list)
            for word in page.get_text("words")[:6000]:
                bounds = pymupdf.Rect(word[:4]) * page.rotation_matrix
                words[tuple(word[5:7])].append((*bounds, word[4], "1.000"))
            extracted = _rows(words, width, height, index, "pdf")
            native_labels = {key for row in extracted if (key := french_intake._total_key(french_intake.normalize(row["text"])))}
            if any(field_path(row["text"].partition(":")[0]) for row in extracted) or len(native_labels) >= 2:
                rows.extend(extracted)
            else:
                pixels = page.get_pixmap(dpi=144, alpha=False)
                if pixels.width * pixels.height > MAX_PIXELS:
                    raise IntakeError("The scanned PDF page is too large")
                png = pixels.tobytes("png")
                first = _ocr(png, pixels.width, pixels.height, index)
                if _recognized(first) < (3, 5) or _ocr_quality(first)[2] < Decimal(".80"):
                    clearer = page.get_pixmap(dpi=180, alpha=False)
                    if clearer.width * clearer.height <= MAX_PIXELS:
                        first = _recover_ocr(clearer.tobytes("png"), clearer.width, clearer.height, index, first, trace)
                rows.extend(first)
        return rows, len(pdf)


def _label(value):
    return "".join(letter for letter in unicodedata.normalize("NFKD", value.lower().translate(ARABIC_NUMERALS))
                   if not unicodedata.combining(letter) and unicodedata.category(letter) != "Cf").strip()


FIELD_BY_LABEL = {_label(label): field for field, labels in LABELS.items() for label in labels}


def field_path(raw):
    label = _label(raw)
    field = FIELD_BY_LABEL.get(label)
    if field:
        return field
    numbered = re.fullmatch(r"(?:line|ligne|سطر) (\d{1,3}) (.+)", label)
    if numbered and 1 <= int(numbered[1]) <= MAX_LINES:
        aliases = {"ht": "net", "tva": "vat", "ttc": "gross", "الكمية": "quantity", "السعر": "unit_price",
                   "الصافي": "net", "الاداء": "vat", "المجموع": "gross", "الوصف": "description"}
        name = aliases.get(numbered[2], numbered[2])
        if name in LINE_FIELDS:
            return f"/lines/{int(numbered[1]) - 1}/{name}"
    path = "/" + label.replace(".", "/")
    if path in LABELS or re.fullmatch(r"/lines/(?:0|[1-9][0-9]{0,2})/[a-z_]+", path):
        base = re.sub(r"^/lines/\d+/", "/lines/0/", path)
        if base in LABELS and (not path.startswith("/lines/") or int(path.split("/")[2]) < MAX_LINES):
            return path
    return None


def visible_value(field, raw):
    value = "".join(letter for letter in raw if unicodedata.category(letter) != "Cf").strip()
    normalized = _label(value)
    if field == "/direction":
        return {"achat": "purchase", "vente": "sale", "شراء": "purchase", "بيع": "sale"}.get(normalized, normalized)
    if field == "/currency" and normalized in ("tnd", "د.ت", "دينار تونسي"):
        return "TND"
    base = re.sub(r"^/lines/\d+/", "/lines/0/", field)
    if base in MONEY_FIELDS:
        # Mixed digit scripts within one monetary token are unreliable in bilingual OCR.
        if re.search(r"[0-9]", value) and re.search(r"[٠-٩۰-۹]", value):
            return None
        value = normalized
        grouped = re.fullmatch(r"([0-9]{1,3}(?:[ \u00a0\u202f٬][0-9]{3})+)([.,][0-9]{1,6})?", value)
        if grouped:
            value = re.sub(r"[ \u00a0\u202f٬]", "", value)
        if re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{3})+,[0-9]{1,6}", value):
            value = value.replace(".", "")
        elif re.fullmatch(r"[0-9]{1,3}(?:,[0-9]{3})+\.[0-9]{1,6}", value):
            value = value.replace(",", "")
        value = value.replace(",", ".")
        return value if re.fullmatch(r"-?[0-9]{1,12}(?:\.[0-9]{1,6})?", value) else None
    if field == "/issued_on":
        translated = value.translate(ARABIC_NUMERALS)
        if match := re.fullmatch(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})", translated):
            day, month, year = map(int, match.groups())
            try:
                return date(year, month, day).isoformat()
            except ValueError:
                return None
        return translated if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", translated) else None
    return value


def row_parts(text):
    label, separator, value = text.partition(":")
    if not separator:
        for gap in reversed(tuple(re.finditer(r"\s+", text))):
            field = field_path(text[:gap.start()])
            if field and (field in MONEY_FIELDS or len(gap.group()) > 1):
                return field, text[gap.end():]
        return None, ""
    field = field_path(label)
    if field or _label(value):
        return field, value
    # OCR may place a left-to-right value before the Arabic field label.
    if not any("\u0600" <= letter <= "\u06ff" for letter in label):
        return None, ""
    for gap in re.finditer(r"\s+", label):
        field = field_path(label[gap.end():])
        if field:
            return field, label[:gap.start()]
    return None, ""


def _extract_rows(rows):
    items = {"type": "invoice", "lines": []}
    anchors = {}
    for row in rows:
        field, value = row_parts(row["text"])
        if field is None or not value.strip():
            continue
        if field in anchors:
            raise IntakeError("The source contains a repeated invoice field")
        value = visible_value(field, value)
        _put(items, field, value)
        anchors[field] = {key: row[key] for key in ("page", "box", "confidence", "method")}
    if items.get("currency") != "TND" or items.get("direction") not in ("purchase", "sale") or not items["lines"]:
        raise IntakeError("The source must visibly identify a TND invoice, its role and invoice lines")
    if any(not line for line in items["lines"]):
        raise IntakeError("The invoice line numbers contain a gap")
    totals = items.get("totals", {})
    rates = [line.get("vat_rate") for line in items["lines"]]
    rate = rates[0]
    if rate is not None and all(value == rate for value in rates) and totals.get("vat") is not None:
        totals["vat_by_rate"] = [{"rate": rate, "value": totals["vat"]}]
        anchors["/totals/vat_by_rate/0/rate"] = anchors["/lines/0/vat_rate"]
        anchors["/totals/vat_by_rate/0/value"] = anchors["/totals/vat"]
    return {"method": "document", "data": items, "anchors": anchors, "source": {"rows": rows[:600]}}


def extract(body, kind):
    if not isinstance(body, bytes) or not 0 < len(body) <= MAX_DOCUMENT_BYTES:
        raise IntakeError("Upload a document of at most 5 MiB")
    if kind == "xml":
        return _extract_xml(body) | {"kind": kind}
    if kind == "pdf":
        rows, pages = _pdf_rows(body)
        return _extract_rows(rows) | {"kind": kind, "pages": pages}
    if kind == "image":
        png, width, height = _image_page(body)
        first = _ocr(png, width, height, 1)
        return _extract_rows(_recover_ocr(png, width, height, 1, first)) | {"kind": kind, "pages": 1}
    raise IntakeError("Choose a supported file type")


def ingest_document(body, kind, **scope):
    """Return the normalized invoice plus its durable extraction snapshot."""
    detected = document_adapters._format(body)
    detected = "image" if detected in ("png", "jpeg") else detected
    if kind != detected:
        raise IntakeError("The uploaded bytes do not match the selected format")
    if not 0 < len(body) <= MAX_DOCUMENT_BYTES:
        raise IntakeError("Upload a document of at most 5 MiB")
    if kind == "json":
        try:
            return ingest_json(body, **scope), None
        except IntakeError:
            snapshot = french_intake.from_json(body, **scope)
            return decode(snapshot, **scope), snapshot
    if kind == "xml":
        try:
            invoice = document_adapters.ingest_document(body, **scope)
        except IntakeError:
            # The namespaced ComptaFlow demo format retains its own labels.
            try:
                snapshot = extract(body, kind)
            except IntakeError:
                # French <Facture> and <Invoice> dialects from the challenge set.
                snapshot = french_intake.from_xml(body, **scope)
            return decode(snapshot, **scope), snapshot
        try:
            preview = body.decode("utf-8-sig")
        except UnicodeError as error:
            raise IntakeError("XML review requires UTF-8 text") from error
        return invoice, {"method": "xml-profile", "kind": kind, "role": scope["expected_role"], "source": preview}
    if kind == "xlsx":
        snapshot = french_intake.from_xlsx(body, **scope)
        return decode(snapshot, **scope), snapshot
    trace = []
    if kind == "pdf":
        rows, pages = _pdf_rows(body, trace)
    elif kind == "image":
        png, width, height = _image_page(body)
        first = _ocr(png, width, height, 1)
        rows, pages = _recover_ocr(png, width, height, 1, first, trace), 1
    else:
        raise IntakeError("Choose a supported file type")
    try:
        snapshot = _extract_rows(rows) | {"kind": kind, "pages": pages}
    except IntakeError:
        snapshot = french_intake.from_rows(
            rows, expected_role=scope.get("expected_role"),
            method="ocr" if kind == "image" else "pdf", kind=kind,
        )
        snapshot["pages"] = pages
        snapshot["kind"] = kind
    snapshot["tool_trace"] = trace
    return decode(snapshot, **scope), snapshot


def decode(extraction, *, case_id, client_id, document_id, expected_role=None):
    body = json.dumps(extraction["data"]).encode()
    invoice = ingest_json(body, case_id=case_id, client_id=client_id, document_id=document_id, expected_role=expected_role)
    evidence = []
    for link in invoice.evidence:
        anchor = extraction["anchors"].get(link.field)
        if extraction["method"] == "manual":
            source = Source(case_id, document_id, "manual", path=link.field)
            status = Observation.CORRECTED if link.status == Observation.OBSERVED else link.status
            evidence.append(replace(link, source=source, confidence=None, status=status))
        elif anchor is None and extraction["method"] == "xml":
            source = Source(case_id, document_id, "xml", path=link.field)
            evidence.append(replace(link, source=source))
        elif anchor is None:
            evidence.append(replace(link, source=Source(case_id, document_id, "document", path=link.field)))
        elif "path" in anchor:
            evidence.append(replace(link, source=Source(case_id, document_id, anchor.get("method","xml"), path=anchor["path"])))
        else:
            source = Source(case_id, document_id, anchor["method"], page=anchor["page"], box=tuple(map(Decimal, anchor["box"])))
            confidence = None if anchor["confidence"] is None else Decimal(anchor["confidence"])
            status = Observation.UNCERTAIN if link.status == Observation.OBSERVED and confidence is not None and confidence < Decimal(".75") else link.status
            evidence.append(replace(link, source=source, confidence=confidence, status=status))
    return replace(invoice, evidence=tuple(evidence))


def preview_page(body, kind, number):
    if kind == "pdf":
        with _open_pdf(body) as pdf:
            if not 1 <= number <= len(pdf):
                raise IntakeError("This source page is unavailable")
            page = pdf[number - 1]
            scale = min(1.5, 1200 / max(page.rect.width, page.rect.height))
            return page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes("png")
    if kind == "image" and number == 1:
        png, _, _ = _image_page(body)
        with Image.open(BytesIO(png)) as source:
            source.thumbnail((1200, 1200))
            buffer = BytesIO()
            source.save(buffer, format="PNG")
            return buffer.getvalue()
    raise IntakeError("This source page is unavailable")
