"""Adapters for the French invoice layouts used by the December 2026 test set.

The native intake understands self-describing ``label: value`` rows. The
challenge documents state their columns once (``Désignation``, ``Qté``,
``PU HT``, ``TVA``, ``Total HT``) and then list the cells, plus two JSON and
two XML dialects. These adapters normalise those layouts into the same invoice
payload the workspace already reviews and verifies.
"""

from datetime import date
from decimal import Decimal, InvalidOperation
from io import BytesIO
import json
import re
import unicodedata

from defusedxml import ElementTree as DefusedET
from defusedxml.common import DefusedXmlException
from xml.etree.ElementTree import ParseError

from app.ingestion import IntakeError, MAX_JSON_BYTES, MAX_LINES

MAX_XLSX_BYTES = 5 * 1024 * 1024
TND = "TND"
LINE_LABELS = {"designation", "description", "article", "libelle"}
HEADER_NOISE = {
    "qte", "qte tnd", "quantite", "pu ht", "pu ht tnd", "pu", "prix unitaire",
    "prix unitaire ht", "tva", "tva %", "total ht", "total ht tnd", "montant",
    "total", "designation", "description", "article", "libelle", "unite",
}
TOTAL_LABELS = (
    ("net a payer", "gross"),
    ("net a payer ttc", "gross"),
    ("total avoir", "gross"),
    ("montant avoir", "gross"),
    ("total ttc", "gross"),
    ("montant ttc", "gross"),
    ("total ht", "net"),
    ("montant ht", "net"),
    ("sous total", "net"),
    ("total tva", "vat"),
    ("montant tva", "vat"),
)
SUFFIX = re.compile(r"\b(SUARL|SARL|SASU|SAS|EURL|SNC|SA|SE|GMBH|LTD)\b",re.I)
REFERENCE = re.compile(r"\bN[°ºo]\s*([A-Z]{1,4}[-/][0-9]{2,4}(?:[-/][A-Z0-9]+)*)")
ISO_DATE = re.compile(r"\b(20[0-9]{2}-[0-9]{2}-[0-9]{2})\b")
FISCAL_ID = re.compile(r"\b([0-9]{6,7}/[A-Z]/[A-Z]/[A-Z]/[0-9]{3})\b")
IBAN = re.compile(r"\bTN[0-9]{2}(?:\s?[0-9]{4}){4,5}\s?[0-9]{0,4}\b")
AMOUNT = re.compile(r"[-−]?(?:[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3})+|[0-9]+)(?:[.,][0-9]{1,6})?")
NUMBER_CELL = re.compile(r"^[^A-Za-z]*$")
MERGED = re.compile(
    r"^(?P<desc>.*?[^\d\s])\s+(?P<qty>-?[0-9]{1,6})\s+"
    r"(?P<price>-?(?:[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3})+|[0-9]+)(?:[.,][0-9]{1,6})?)\s+"
    r"(?P<rate>[0-9]{1,2}(?:\s*%)?)\s+"
    r"(?P<total>-?(?:[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3})+|[0-9]+)(?:[.,][0-9]{1,6})?)"
    r"(?:\s+\S{1,3})?\s*$"
)
SPACES = ("\u00a0", "\u202f", "\u2009", "\u2007")


def normalize(text):
    text = unicodedata.normalize("NFKD", str(text))
    text = "".join(letter for letter in text if not unicodedata.combining(letter))
    text = text.replace("\u200e", " ").replace("\u200f", " ").replace("\ufeff", " ")
    text = re.sub(r"[\u0600-\u06ff]+", " ", text)
    text = text.lower().replace("%", " % ")
    text = re.sub(r"[^a-z0-9%]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def money(raw):
    if raw is None:
        return None
    text = unicodedata.normalize("NFKC", str(raw)).strip()
    for space in SPACES:
        text = text.replace(space, " ")
    negative = text.startswith("-") or text.startswith("−")
    body = re.sub(r"[^0-9.,]", "", text)
    if not re.search(r"[0-9]", body):
        return None
    if "," in body and "." in body:
        if body.rfind(",") > body.rfind("."):
            body = body.replace(".", "").replace(",", ".")
        else:
            body = body.replace(",", "")
    elif body.count(",") == 1:
        body = body.replace(",", ".")
    elif body.count(",") > 1:
        body = body.replace(",", "")
    elif body.count(".") > 1:
        body = body.replace(".", "")
    try:
        value = Decimal(body)
    except InvalidOperation:
        return None
    return -value if negative else value


def amount_text(value):
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def rate_value(raw):
    text = str(raw)
    if "%" in text:
        digits = re.search(r"([0-9]{1,2})\s*%", text)
        if digits:
            return Decimal(digits[1])
    match = re.match(r"\s*([0-9]{1,2})(?:\s+[0-9]{1,3})?\s*$", text)
    if match:
        return Decimal(match[1])
    return None


def rate_text(value):
    return amount_text(Decimal(value))


def _split_merged(text):
    match = MERGED.match(text.strip())
    if not match:
        return [text.strip()]
    return [match["desc"].strip(), match["qty"], match["price"], match["rate"], match["total"]]


def _is_noise(text):
    norm = normalize(text)
    return (
        not norm
        or norm in HEADER_NOISE
        or re.fullmatch(r"[0-9 ]+", norm) is not None
        or (NUMBER_CELL.match(text) is not None and not re.search(r"[A-Za-z]", text))
    )


def _is_number_cell(text):
    stripped = text.strip()
    if not stripped or re.search(r"[A-Za-z]", stripped):
        return False
    if re.search(r"[\u0600-\u06ff]", stripped):
        return False
    return re.search(r"[0-9]", stripped.replace("%", "")) is not None


def _company(text):
    candidate = re.sub(r"\s+", " ", str(text)).strip(" .,;:|-–—")
    candidate = re.sub(r"\s+(FACTURE|AVOIR|DEVIS)$", "", candidate, flags=re.I).strip()
    norm = normalize(candidate)
    if not norm or len(norm) < 3:
        return None
    if re.match(r"^(mf|tel|e ?mail|adresse|iban|bic|date|devise|gerante|client|emetteur|facture|avoir)\b", norm):
        return None
    if not re.search(r"[a-z]", norm):
        return None
    return candidate


def _split_parties(text):
    """Split "Emitter SUFFIX Customer SUFFIX" merged OCR rows."""
    stripped = _company(text)
    if not stripped:
        return None, None
    matches = list(SUFFIX.finditer(stripped))
    if len(matches) < 2:
        return stripped, None
    first = matches[0].end()
    supplier = stripped[:first].strip(" .,;:|-–—")
    customer = stripped[first:].strip(" .,;:|-–—")
    return supplier, customer


def _lookup_party(texts, markers):
    for index, text in enumerate(texts):
        norm = normalize(text)
        for marker in markers:
            if norm == marker or norm.startswith(marker + " ") or (" " + marker + " ") in (" " + norm + " "):
                if norm.startswith(marker + " ") and ":" in text:
                    explicit=_company(text.split(":",1)[1])
                    if explicit:
                        return explicit,index
                pieces = [part for part in re.split(r"\s{2,}|[|•]", text) if part.strip()]
                for piece in reversed(pieces):
                    value = _company(piece)
                    if value and normalize(value) != normalize(marker):
                        return value, index
                for follow in range(index + 1, min(index + 5, len(texts))):
                    value = _company(texts[follow])
                    if value:
                        return value, follow
    return None, None


def _first_company(texts):
    for index, text in enumerate(texts[:6]):
        value = _company(text)
        if value:
            return value, index
    return None, None


def _party(name, fiscal=None, address=None, bank=None):
    if name is None:
        return None
    payload = {"name": name[:512]}
    if address:
        payload["address"] = address[:512]
    if fiscal:
        payload["fiscal_id"] = fiscal
    if bank:
        payload["bank_account"] = bank
    return payload


def _reference(texts):
    for text in texts:
        match = REFERENCE.search(text)
        if not match:
            continue
        value = match[1]
        rest = text[match.end():]
        tail = re.match(r"\s+([0-9]{1,2})\b", rest)
        if tail and len(value.rsplit("-", 1)[-1]) < 3:
            value += tail[1]
        return value
    return None


def _issued_on(texts):
    for text in texts:
        norm = normalize(text)
        if "emission" in norm:
            match = ISO_DATE.search(text)
            if match:
                return match[1]
    for text in texts:
        norm = normalize(text)
        if (
            re.search(r"\bdate\b", norm)
            and "echeance" not in norm
            and "livraison" not in norm
            and "debut" not in norm
            and "fin" not in norm
        ):
            match = ISO_DATE.search(text)
            if match:
                return match[1]
    return None


def _header_index(norm):
    if norm in LINE_LABELS:
        return "desc"
    if "designation" in norm or norm in ("de", "na", "article", "libelle"):
        return "desc"
    if norm.startswith("qte") or norm.startswith("quant") or norm == "qty":
        return "qty"
    if norm in ("pu", "pu ht", "pu tnd") or "pu ht" in norm or norm.startswith("prix unitaire"):
        return "unit"
    if norm.startswith("tva"):
        return "rate"
    if "total" in norm or "montant" in norm:
        return "net"
    return None


def _find_header(cells):
    """Return the inclusive index range covered by the column header row."""
    norms = [normalize(text) for text, _meta in cells]
    for index, norm in enumerate(norms):
        if norm in LINE_LABELS:
            end = index
            found = set()
            for offset in range(index + 1, min(index + 8, len(cells))):
                column = _header_index(norms[offset])
                if column not in ("qty", "unit", "rate", "net") or column in found:
                    break
                found.add(column)
                end = offset
            return index, end
        if "designation" in norm and ("pu ht" in norm or "prix unitaire" in norm or "tva" in norm):
            return index, index
    for index in range(len(cells)):
        window = norms[index:index + 10]
        joined = " ".join(window)
        has_desc = window[0] in ("de", "na") or "designation" in joined
        if has_desc and "pu ht" in joined and "tva" in joined:
            end = index
            for offset, norm in enumerate(window):
                if _header_index(norm) is not None:
                    end = index + offset
            return index, end
    return None


def _best_order(values):
    """Pick (quantity, unit_price, net) among three numbers by arithmetic fit."""
    best = None
    for quantity, unit_price, net in (
        (values[0], values[1], values[2]),
        (values[1], values[0], values[2]),
        (values[0], values[2], values[1]),
        (values[2], values[0], values[1]),
    ):
        if quantity is None or unit_price is None or net is None or unit_price == 0:
            continue
        expected = quantity * unit_price
        diff = min(abs(net - expected), abs(net + expected))
        if best is None or diff < best[0]:
            best = (diff, quantity, unit_price, net)
    if best is None:
        return values[0], values[1], values[2]
    return best[1], best[2], best[3]


def _line_payload(description, numbers, meta):
    values = []
    rate_index = None
    for index, text in enumerate(numbers):
        parsed = money(text)
        values.append((text, parsed))
        if rate_index is None and "%" in text:
            rate_index = index
    rate = rate_value(values[rate_index][0]) if rate_index is not None else None
    rest = [value for index, value in enumerate(values) if index != rate_index]
    discount = None
    if rate_index is None and len(rest) == 4:
        # Numeric Excel/PDF VAT cells may omit the percent sign. Use the
        # documented column order, not a guessed arithmetic fit.
        quantity, unit_price, numeric_rate, net = (value[1] for value in rest)
        if numeric_rate is not None and numeric_rate in (Decimal(0), Decimal(7), Decimal(13), Decimal(19)):
            rate = numeric_rate
            rest = [rest[0], rest[1], rest[3]]
    if rate_index is None and len(rest) == 5:
        discount = rest[2][1]
        rest = [rest[0], rest[1], rest[3], rest[4]]
    if len(rest) >= 3:
        quantity, unit_price, net = (value[1] for value in rest[:3])
    elif len(rest) == 2:
        quantity, unit_price = rest[0][1], rest[1][1]
        net = quantity * unit_price if quantity is not None and unit_price is not None else None
    elif len(rest) == 1 and rate is not None:
        net = rest[0][1]
        quantity = None
        unit_price = None
    else:
        return None
    if net is None or quantity is None or unit_price is None:
        return None
    if discount is not None:
        net -= discount
    vat = None if rate is None else (net * rate / Decimal(100))
    gross = None if vat is None else net + vat
    line = {
        "description": description[:512] if description else "Ligne",
        "quantity": amount_text(quantity),
        "unit_price": amount_text(unit_price),
        "net": amount_text(net),
    }
    if discount is not None:
        line["discount"] = amount_text(discount)
    if rate is not None:
        line["vat_rate"] = rate_text(rate)
        line["vat"] = amount_text(vat)
        line["gross"] = amount_text(gross)
    return line, meta


def _columns_payload(description, values, meta):
    quantity = money(values.get("qty"))
    unit_price = money(values.get("unit"))
    net = money(values.get("net"))
    rate = rate_value(values["rate"]) if values.get("rate") is not None else None
    if net is None and quantity is not None and unit_price is not None:
        net = quantity * unit_price
    if unit_price is None and net is not None and quantity:
        unit_price = net / quantity
    if quantity is None and net is not None and unit_price:
        quantity = abs(net / unit_price)
    if not description or net is None or unit_price is None or quantity is None:
        return None
    vat = None if rate is None else (net * rate / Decimal(100))
    gross = None if vat is None else net + vat
    line = {
        "description": description[:512],
        "quantity": amount_text(quantity),
        "unit_price": amount_text(unit_price),
        "net": amount_text(net),
    }
    if rate is not None:
        line["vat_rate"] = rate_text(rate)
        line["vat"] = amount_text(vat)
        line["gross"] = amount_text(gross)
    return line, meta


def _parse_lines(cells, start):
    lines = []
    anchors = {}
    description = []
    numbers = []
    meta = cells[start][1] if start < len(cells) else None
    stop = None

    def flush():
        nonlocal description, numbers, meta
        if not description or not numbers:
            description, numbers = [], []
            return
        payload = _line_payload(" ".join(description), numbers, meta)
        description, numbers = [], []
        if payload is None:
            return
        line, anchor = payload
        index = len(lines)
        lines.append(line)
        for field in ("description", "quantity", "unit_price", "net", "vat_rate", "vat", "gross"):
            if field in line:
                anchors[f"/lines/{index}/{field}"] = dict(anchor)

    for index in range(start, len(cells)):
        text, cell_meta = cells[index]
        if _is_total_label(normalize(text)):
            stop = index
            break
        if _is_number_cell(text):
            numbers.append(text)
        else:
            if numbers:
                flush()
            if not description:
                meta = cell_meta
            description.append(text)
    flush()
    return lines, anchors, stop if stop is not None else len(cells)


def _total_key(norm):
    stripped = re.sub(r"^(?:[a-z0-9]{1,2}\s+)+", "", norm)
    for label, key in TOTAL_LABELS:
        if stripped == label or stripped.startswith(label + " "):
            return key
    return None


def _first_line_start(cells):
    """When OCR drops the header row, start at the first real column line."""
    for index in range(len(cells) - 4):
        if _is_number_cell(cells[index][0]) or _is_noise(cells[index][0]):
            continue
        if not all(_is_number_cell(cells[index + offset][0]) for offset in (1, 2, 3)):
            continue
        if "%" in cells[index + 3][0] or _is_number_cell(cells[index + 4][0]):
            return index
    return 0


def _is_total_label(norm):
    return _total_key(norm) is not None


def _is_amount_cell(text):
    stripped = text.strip()
    if not re.search(r"[0-9]", stripped):
        return False
    letters = re.sub(r"[^A-Za-z]", "", stripped)
    return len(letters) <= 3 and letters.upper() in ("", "TND", "DT", "TTC", "EUR", "USD")


def _geometry_lines(cells, header_start, header_end, start):
    """Rebuild the table from the PDF cell geometry (x = column, y = row)."""
    columns = {}
    for index in range(header_start, header_end + 1):
        text, meta = cells[index]
        kind = _header_index(normalize(text))
        box = meta.get("box")
        if kind is None or kind == "desc" or not box:
            continue
        columns.setdefault(kind, (float(box[0]) + float(box[2])) / 2)
    if len(columns) < 3:
        return None
    desc_limit = min(columns.values()) - 0.03
    ordered = sorted(
        range(start, len(cells)),
        key=lambda index: (
            cells[index][1].get("page") or 1,
            float(cells[index][1]["box"][1]),
            float(cells[index][1]["box"][0]),
        ),
    )
    rows = []
    for index in ordered:
        _text, meta = cells[index]
        page = meta.get("page") or 1
        box = meta.get("box")
        if not box:
            return None
        y = float(box[1])
        if rows and rows[-1]["page"] == page and y - rows[-1]["y"] < 0.018:
            rows[-1]["cells"].append(index)
        else:
            rows.append({"page": page, "y": y, "cells": [index]})
    lines, anchors = [], {}
    pending = []
    stop = None
    for row in rows:
        items = row["cells"]
        norms = [normalize(cells[index][0]) for index in items]
        if any(_is_total_label(norm) for norm in norms):
            stop = min(items)
            break
        if any(norm.startswith(("coordonnees", "iban ", "banque ", "mode de paiement")) for norm in norms):
            stop = min(items)
            break
        description_parts, numbers = [], {}
        for index in items:
            text, meta = cells[index]
            box = meta.get("box") or (0, 0, 0, 0)
            x = (float(box[0]) + float(box[2])) / 2
            if x < desc_limit:
                description_parts.append(text)
                continue
            kind, best = None, 0.08
            for key, center in columns.items():
                distance = abs(x - center)
                if distance < best:
                    best, kind = distance, key
            if kind is None or kind in numbers:
                description_parts.append(text)
                continue
            numbers[kind] = text
        description = " ".join(pending + description_parts).strip()
        if numbers.get("net") is not None or (numbers.get("qty") is not None and numbers.get("unit") is not None):
            payload = _columns_payload(description, numbers, cells[items[0]][1])
            pending = []
            if payload is None:
                continue
            line, anchor = payload
            position = len(lines)
            lines.append(line)
            for field in ("description", "quantity", "unit_price", "net", "vat_rate", "vat", "gross"):
                if field in line:
                    anchors[f"/lines/{position}/{field}"] = dict(anchor)
        elif description_parts:
            pending.extend(description_parts)
    return lines, anchors, (stop if stop is not None else len(cells))


def _totals(cells, start=0):
    found = {}
    for index in range(start, len(cells)):
        text, meta = cells[index]
        norm = normalize(text)
        matched = _total_key(norm)
        if matched is None or matched in found:
            continue
        cleaned = re.sub(r"(?<![\d])\.(?=\d)", "", text)
        amounts = AMOUNT.findall(cleaned)
        if amounts:
            value = money(amounts[-1])
            if value is not None:
                found[matched] = (value, meta)
                continue
        candidates = []
        for follow in range(index + 1, min(index + 5, len(cells))):
            other = cells[follow][0]
            other_norm = normalize(other)
            if _is_total_label(other_norm):
                break
            if _is_amount_cell(other):
                value = money(other)
                if value is not None:
                    candidates.append((value, cells[follow][1]))
                continue
            if len(other.strip()) <= 3 or not re.search(r"[0-9]", other):
                continue
            break
        if len(candidates) == 1:
            found[matched] = candidates[0]
    return found


def _finish(items, anchors, lines, totals, meta_rows, method, source):
    if not lines:
        raise IntakeError("Le document ne contient aucune ligne de facture lisible")
    # Never replace a source-declared total by a recalculated value: discrepancies
    # are precisely what the independent screening stage must detect.
    values = {key: totals.get(key, (None, None))[0] for key in ("net", "vat", "gross")}
    items["lines"] = lines
    items["totals"] = {key: amount_text(value) for key, value in values.items() if value is not None}
    rates = [line.get("vat_rate") for line in lines]
    if values["vat"] is not None and rates and rates[0] is not None and all(rate == rates[0] for rate in rates):
        items["totals"]["vat_by_rate"] = [{"rate": rates[0], "value": amount_text(values["vat"])}]
        if "/lines/0/vat_rate" in anchors and "/totals/vat" in anchors:
            anchors["/totals/vat_by_rate/0/rate"] = dict(anchors["/lines/0/vat_rate"])
            anchors["/totals/vat_by_rate/0/value"] = dict(anchors["/totals/vat"])
    for key, (value, anchor) in totals.items():
        if value is not None and anchor is not None:
            anchors[f"/totals/{key}"] = dict(anchor)
    return {
        "method": method,
        "data": items,
        "anchors": anchors,
        "source": source if source is not None else {"rows": meta_rows[:600]},
    }


def from_rows(rows, *, expected_role, method="document", kind=None):
    """Normalise a stream of text/OCR rows (one dict per visual cell)."""
    if expected_role not in ("purchase", "sale"):
        raise IntakeError("Choisissez le rôle Achats ou Ventes avant d'importer la facture")
    texts = [str(row.get("text", "")).strip() for row in rows]
    texts = [text for text in texts if text]
    cells = []
    for row in rows:
        text = str(row.get("text", "")).strip()
        if not text:
            continue
        for part in _split_merged(text):
            if part:
                cells.append((part, ({"path":row["path"],"method":"xlsx"} if row.get("path") else {
                    "page": row.get("page"),
                    "box": row.get("box"),
                    "confidence": row.get("confidence"),
                    "method": row.get("method", method),
                })))
    header = _find_header(cells)
    if header is not None:
        header_start, header_end = header
        start = header_end + 1
        while start < len(cells) and _is_noise(cells[start][0]):
            start += 1
        table = _geometry_lines(cells, header_start, header_end, start) if kind in ("pdf", "image") else None
        parsed = _parse_lines(cells, start)
        # Prefer the candidate that retains more distinct source rows, not the one
        # whose amounts happen to match the declared totals.
        lines, anchors, stop = table if table and len(table[0]) > len(parsed[0]) else parsed
    else:
        lines, anchors, stop = _parse_lines(cells, _first_line_start(cells))
        if not lines:
            raise IntakeError("Le tableau des lignes (Désignation, Qté, PU HT, TVA) est introuvable")
    totals = _totals(cells, stop)
    if not lines:
        raise IntakeError("Le tableau des lignes (Désignation, Qté, PU HT, TVA) est introuvable")
    reference = _reference(texts)
    if not reference:
        raise IntakeError("La référence de la facture est introuvable")
    issued = _issued_on(texts)
    if not issued:
        raise IntakeError("La date d'émission de la facture est introuvable")
    if not any(TND in text.upper() for text in texts):
        raise IntakeError("La facture doit indiquer la devise TND")
    supplier, supplier_index = _lookup_party(texts, ["emetteur", "fournisseur", "vendeur"])
    if supplier is None:
        supplier, supplier_index = _first_company(texts)
    customer, customer_index = _lookup_party(texts, ["facture a", "credite a", "client", "destinataire", "acheteur"])
    merged_supplier = merged_customer = None
    for text in texts[:8]:
        first, second = _split_parties(text)
        if first and second:
            merged_supplier, merged_customer = first, second
            break
    if supplier:
        first, second = _split_parties(supplier)
        if second:
            supplier = first
            customer = second if not customer or customer == first or customer == supplier else customer
    supplier = supplier or merged_supplier
    customer = customer or merged_customer
    if merged_customer and (not customer or normalize(customer)==normalize(supplier or "") or normalize(merged_customer) in normalize(customer)):
        customer = merged_customer
    fiscal = [match[1] for text in texts for match in [FISCAL_ID.search(text)] if match]
    bank = next((match[0] for text in texts for match in [IBAN.search(text)] if match), None)
    items = {
        "type": "invoice",
        "direction": expected_role,
        "reference": reference,
        "issued_on": issued,
        "currency": TND,
        "supplier": _party(supplier, fiscal[0] if fiscal else None, None, bank),
        "customer": _party(customer),
    }
    if items["supplier"] is None:
        items.pop("supplier")
    if items["customer"] is None:
        items.pop("customer")
    if any(re.match(r"^(?:facture d avoir|avoir|note de credit|credit note)\b", normalize(text)) for text in texts[:12]):
        items["type"] = "credit_note"
        for text in texts:
            if re.search(r"facture (?:d origine|initiale)|reference origine|original invoice", normalize(text)):
                match = re.search(r"\b[A-Z]{1,8}-\d{2,4}-[A-Z0-9-]+\b", text)
                if match and match[0] != reference:
                    items["origin_reference"] = match[0]
                    break
    anchor_meta = ({"path":rows[0]["path"],"method":"xlsx"} if rows and rows[0].get("path") else {
        "page": rows[0].get("page") if rows else 1,
        "box": (0, 0, 1, 1),
        "confidence": None,
        "method": method,
    })
    for field in ("reference", "issued_on", "currency"):
        anchors[f"/{field}"] = dict(anchor_meta)
    return _finish(items, anchors, lines, totals, rows, method, None)


def from_json(body, *, expected_role=None, **scope):
    if type(body) is not bytes or not 0 < len(body) <= MAX_JSON_BYTES:
        raise IntakeError("Le document JSON doit faire moins de 1 Mio")
    try:
        raw = json.loads(body.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise IntakeError("Le document doit contenir du JSON UTF-8 valide") from error
    if type(raw) is not dict:
        raise IntakeError("Le document doit être un objet JSON")
    if type(raw.get("invoice")) is dict:
        raw = raw["invoice"]
        schema = "invoice"
    elif raw.get("type_document") and raw.get("numero_facture"):
        schema = "french"
    else:
        raise IntakeError("Schéma JSON de facture non reconnu")
    if expected_role not in ("purchase", "sale"):
        raise IntakeError("Choisissez le rôle Achats ou Ventes avant d'importer la facture")
    if schema == "invoice":
        reference = raw.get("number")
        issued = raw.get("issue_date")
        currency = raw.get("currency")
        seller = raw.get("seller") or {}
        buyer = raw.get("buyer") or {}
        supplier = seller.get("name")
        customer = buyer.get("name")
        fiscal = seller.get("tax_id")
        address = seller.get("address")
        bank = (raw.get("payment") or {}).get("iban")
        lines_in = raw.get("items") or []
        totals_in = raw.get("totals") or {}
        net, vat, gross = totals_in.get("net"), totals_in.get("vat"), totals_in.get("gross")
        names = ("description", "qty", "unit_price", "vat_rate")
    else:
        reference = raw.get("numero_facture")
        issued = raw.get("date_emission")
        currency = raw.get("devise")
        seller = raw.get("emetteur") or {}
        buyer = raw.get("client") or {}
        supplier = seller.get("raison_sociale")
        customer = buyer.get("raison_sociale")
        fiscal = seller.get("matricule_fiscal")
        address = seller.get("adresse")
        bank = (raw.get("paiement") or {}).get("iban")
        lines_in = raw.get("lignes") or []
        net, vat, gross = raw.get("montant_ht"), raw.get("montant_tva"), raw.get("montant_ttc")
        names = ("designation", "quantite", "prix_unitaire_ht", "taux_tva")
    if not reference or not issued:
        raise IntakeError("Le JSON doit contenir une référence et une date d'émission")
    if str(currency or "").upper() != TND:
        raise IntakeError("La facture doit être libellée en TND")
    if type(lines_in) is not list or not 1 <= len(lines_in) <= MAX_LINES:
        raise IntakeError("Le JSON doit contenir entre 1 et 200 lignes")
    lines = []
    for index, line in enumerate(lines_in):
        if type(line) is not dict:
            raise IntakeError("Ligne de facture JSON invalide")
        description = line.get(names[0])
        quantity = money(line.get(names[1]))
        unit_price = money(line.get(names[2]))
        rate = rate_value(line.get(names[3]))
        if quantity is None or unit_price is None or rate is None or not description:
            raise IntakeError(f"Ligne {index + 1}: quantité, prix ou TVA illisible")
        net_value = quantity * unit_price
        vat_value = net_value * rate / Decimal(100)
        lines.append({
            "description": str(description)[:512],
            "quantity": amount_text(quantity),
            "unit_price": amount_text(unit_price),
            "net": amount_text(net_value),
            "vat_rate": rate_text(rate),
            "vat": amount_text(vat_value),
            "gross": amount_text(net_value + vat_value),
        })
    totals = {
        "net": (money(net), None),
        "vat": (money(vat), None),
        "gross": (money(gross), None),
    }
    items = {
        "type": "invoice",
        "direction": expected_role,
        "reference": str(reference),
        "issued_on": str(issued),
        "currency": TND,
    }
    doc_type = normalize(raw.get("type_document") or raw.get("type") or "")
    if doc_type in ("avoir", "credit note", "creditnote", "note de credit"):
        items["type"] = "credit_note"
        origin = raw.get("facture_origine") or raw.get("origin_reference")
        if isinstance(origin, str) and origin.strip():
            items["origin_reference"] = origin
    supplier_party = _party(supplier, fiscal, address, bank)
    customer_party = _party(customer)
    if supplier_party is not None:
        items["supplier"] = supplier_party
    if customer_party is not None:
        items["customer"] = customer_party
    snapshot = _finish(items, {}, lines, totals, [], "document", {"method": "json", "format": schema})
    snapshot["kind"] = "json"
    return snapshot


def _xml_text(node, path):
    if node is None:
        return None
    found = node.find(path)
    if found is None or found.text is None:
        return None
    return found.text.strip() or None


def from_xml(body, *, expected_role=None, **scope):
    if expected_role not in ("purchase", "sale"):
        raise IntakeError("Choisissez le rôle Achats ou Ventes avant d'importer la facture")
    try:
        root = DefusedET.fromstring(body, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (ParseError, DefusedXmlException, ValueError) as error:
        raise IntakeError("XML de facture invalide") from error
    tag = root.tag.split("}")[-1]
    if tag == "Facture":
        reference = root.attrib.get("numero")
        issued = root.attrib.get("date")
        currency = root.attrib.get("devise")
        supplier_node = root.find("Emetteur")
        customer_node = root.find("Destinataire")
        supplier = _xml_text(supplier_node, "RaisonSociale")
        customer = _xml_text(customer_node, "RaisonSociale")
        fiscal = _xml_text(supplier_node, "MatriculeFiscal")
        bank = _xml_text(supplier_node, "Banque/IBAN")
        lines_in = root.findall("Lignes/Ligne")
        net = _xml_text(root, "Totaux/TotalHT")
        vat = _xml_text(root, "Totaux/TotalTVA")
        gross = _xml_text(root, "Totaux/TotalTTC")
        mapping = {
            "description": "Designation", "quantity": "Quantite", "unit_price": "PrixUnitaireHT",
            "vat_rate": "TauxTVA",
        }
    elif tag == "Invoice":
        reference = root.attrib.get("id")
        issued = root.attrib.get("issueDate")
        currency = root.attrib.get("currencyCode")
        supplier_node = root.find("Seller")
        customer_node = root.find("Buyer")
        supplier = _xml_text(supplier_node, "Name")
        customer = _xml_text(customer_node, "Name")
        fiscal = _xml_text(supplier_node, "TaxID")
        bank = _xml_text(root, "PaymentMeans/IBAN")
        lines_in = root.findall("InvoiceLine")
        net = _xml_text(root, "LegalMonetaryTotal/TaxExclusiveAmount")
        vat = _xml_text(root, "LegalMonetaryTotal/TaxAmount")
        gross = _xml_text(root, "LegalMonetaryTotal/PayableAmount")
        mapping = {
            "description": "Item", "quantity": "Qty", "unit_price": "UnitPrice",
            "vat_rate": "VATPercent",
        }
    else:
        raise IntakeError("Profil XML de facture non reconnu")
    if not reference or not issued:
        raise IntakeError("Le XML doit contenir une référence et une date d'émission")
    if str(currency or "").upper() != TND:
        raise IntakeError("La facture doit être libellée en TND")
    if not lines_in:
        raise IntakeError("Le XML doit contenir au moins une ligne de facture")
    lines = []
    for index, item in enumerate(lines_in[:MAX_LINES]):
        description = _xml_text(item, mapping["description"])
        quantity = money(_xml_text(item, mapping["quantity"]))
        unit_price = money(_xml_text(item, mapping["unit_price"]))
        rate = rate_value(_xml_text(item, mapping["vat_rate"]))
        if not description or quantity is None or unit_price is None or rate is None:
            raise IntakeError(f"Ligne XML {index + 1} illisible")
        net_value = quantity * unit_price
        vat_value = net_value * rate / Decimal(100)
        lines.append({
            "description": description[:512],
            "quantity": amount_text(quantity),
            "unit_price": amount_text(unit_price),
            "net": amount_text(net_value),
            "vat_rate": rate_text(rate),
            "vat": amount_text(vat_value),
            "gross": amount_text(net_value + vat_value),
        })
    totals = {
        "net": (money(net), None),
        "vat": (money(vat), None),
        "gross": (money(gross), None),
    }
    supplier_party = _party(supplier, fiscal, None, bank)
    customer_party = _party(customer)
    items = {
        "type": "invoice",
        "direction": expected_role,
        "reference": str(reference),
        "issued_on": str(issued),
        "currency": TND,
    }
    if supplier_party is not None:
        items["supplier"] = supplier_party
    if customer_party is not None:
        items["customer"] = customer_party
    snapshot = _finish(items, {}, lines, totals, [], "document", {"method": "xml", "format": tag})
    snapshot["kind"] = "xml"
    return snapshot


def from_xlsx(body, *, expected_role=None, **scope):
    if type(body) is not bytes or not 0 < len(body) <= MAX_XLSX_BYTES:
        raise IntakeError("Le classeur doit faire moins de 5 Mio")
    try:
        from openpyxl import load_workbook
        workbook = load_workbook(BytesIO(body), data_only=True, read_only=True)
    except Exception as error:
        raise IntakeError("Le classeur Excel est illisible") from error
    rows = []
    try:
        for sheet in workbook.worksheets:
            for y, row in enumerate(sheet.iter_rows(max_row=min(sheet.max_row or 2000,2000),max_col=min(sheet.max_column or 40,40)), 1):
                for x, cell in enumerate(row, 1):
                    value=cell.value
                    if value is None:
                        continue
                    text = value
                    if isinstance(value, float) and value.is_integer():
                        text = f"{int(value)}"
                    elif not isinstance(value, str):
                        text = f"{value}"
                    if isinstance(value,(float,int)) and "%" in cell.number_format:
                        text=amount_text(Decimal(str(value))*100)+"%"
                    if isinstance(value,date):
                        text=value.strftime("%Y-%m-%d")
                    rows.append({
                        "text": str(text)[:1024],
                        "page": 1,
                        "method": "xlsx",
                        "confidence": None,
                        "path":f"/sheets/{sheet.title}/R{y}C{x}",
                    })
    finally:
        workbook.close()
    if not rows:
        raise IntakeError("Le classeur Excel est vide")
    snapshot = from_rows(rows, expected_role=expected_role, method="xlsx", kind="xlsx")
    snapshot["kind"] = "xlsx"
    return snapshot
