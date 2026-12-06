"""Bounded JSON invoice intake with field-level source pointers."""

from datetime import date
from hashlib import sha256
import json
import re
from uuid import uuid4

from app.contracts import (
    Direction, Evidence, Identifier, IntentPlan, Invoice, InvoiceLine,
    Observation, Party, Source, Totals, VatTotal, decimal_from_wire,
)

MAX_JSON_BYTES = 1024 * 1024
MAX_LINES = 200
MAX_TEXT = 512
DECIMAL_PATTERN = re.compile(r"-?[0-9]{1,12}(?:\.[0-9]{1,6})?")
CASE_PERIOD = re.compile(r"[0-9]{4}-(?:0[1-9]|1[0-2])")
REQUIRED = (Direction.PURCHASE, Direction.SALE)


def roles_for(intent):
    return () if intent in ("invoice_review", "fraud_review") else REQUIRED


class IntakeError(ValueError):
    """The operator can correct the supplied request or source document."""


def _object_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise IntakeError("JSON contains a repeated field")
        result[key] = value
    return result


def _shape(value, allowed, label):
    if type(value) is not dict or value.keys() - set(allowed):
        raise IntakeError(f"{label} contains unsupported fields or has the wrong shape")
    return value


def _text(value):
    if type(value) is not str or not value.strip() or len(value) > MAX_TEXT:
        raise IntakeError("A text field is blank, invalid, or too long")
    return value


def _amount(value):
    if type(value) is not str or not DECIMAL_PATTERN.fullmatch(value):
        raise IntakeError("Use a nonnegative decimal string with up to six decimal places")
    return decimal_from_wire(value)


def _date(value):
    if type(value) is not str or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise IntakeError("Use an invoice date in YYYY-MM-DD format")
    return date.fromisoformat(value)


def _currency(value):
    if value != "TND":
        raise IntakeError("The demo supports one reporting currency, TND")
    return value


def _intent(request, period, roles, *, assessed=False, intent=None):
    if not CASE_PERIOD.fullmatch(period):
        raise IntakeError("Choose a period in YYYY-MM format")
    terms = set(re.findall(r"[^\W_]+", _text(request).casefold()))
    if not assessed and not terms.intersection({"invoice", "invoices", "facture", "factures", "فواتير", "فاتورة"}):
        raise IntakeError("The request must concern invoice analysis")
    present = set(roles)
    required = roles_for(intent)
    outputs = {"invoice_review": ("verified_invoices",), "fraud_review": ("reviewed_findings",)}.get(
        intent, ("accounting_review", "excel_workbook"),
    )
    return IntentPlan(str(uuid4()), intent or "invoice_analysis", required,
                      tuple(role for role in required if role not in present), outputs)


class _Fields:
    def __init__(self, case_id, document_id):
        self.case_id = case_id
        self.document_id = document_id
        self.evidence = []

    def read(self, value, key, parse, parent=""):
        path = f"{parent}/{key}"
        raw = value.get(key)
        self.evidence.append(Evidence(
            sha256(f"{self.document_id}:{path}".encode()).hexdigest(),
            path,
            Source(self.case_id, self.document_id, "json", path=path),
            Observation.MISSING if raw is None else Observation.OBSERVED,
        ))
        return None if raw is None else parse(raw)

    def party(self, value, key):
        raw = self.read(value, key, lambda item: _shape(
            item, ("name", "address", "fiscal_id", "bank_account"), key,
        ))
        if raw is None:
            return None
        parent = f"/{key}"
        name = self.read(raw, "name", _text, parent)
        address = self.read(raw, "address", _text, parent)
        fiscal = self.read(raw, "fiscal_id", _text, parent)
        bank = self.read(raw, "bank_account", _text, parent)
        return Party(
            name, address,
            (Identifier("fiscal_id", fiscal),) if fiscal is not None else (),
            (Identifier("bank_account", bank),) if bank is not None else (),
        )

    def lines(self, values):
        if type(values) is not list or not 1 <= len(values) <= MAX_LINES:
            raise IntakeError("Provide between one and 200 invoice lines")
        monetary_fields = ("quantity", "unit_price", "discount", "net", "vat_rate", "vat", "gross")
        result = []
        for index, raw in enumerate(values):
            line = _shape(raw, ("description", *monetary_fields), "Invoice line")
            parent = f"/lines/{index}"
            description = self.read(line, "description", _text, parent)
            amounts = tuple(self.read(line, key, _amount, parent) for key in monetary_fields)
            result.append(InvoiceLine(f"line-{index + 1}", description, *amounts))
        return tuple(result)

    def totals(self, values):
        raw = _shape(values, ("net", "vat", "gross", "vat_by_rate"), "Invoice totals")
        amounts = [self.read(raw, key, _amount, "/totals") for key in ("net", "vat", "gross")]
        tax = raw.get("vat_by_rate", [])
        if type(tax) is not list or len(tax) > MAX_LINES:
            raise IntakeError("Invalid VAT breakdown")
        breakdown = []
        for index, row in enumerate(tax):
            row = _shape(row, ("rate", "value"), "VAT breakdown row")
            parent = f"/totals/vat_by_rate/{index}"
            rate = self.read(row, "rate", _amount, parent)
            value = self.read(row, "value", _amount, parent)
            if rate is None or value is None:
                raise IntakeError("Each VAT breakdown row needs a rate and amount")
            breakdown.append(VatTotal(rate, value))
        if len({item.rate for item in breakdown}) != len(breakdown):
            raise IntakeError("VAT breakdown contains repeated rates")
        return Totals(*amounts, tuple(breakdown))


def ingest_json(data, *, case_id, client_id, document_id, expected_role=None):
    if type(data) is not bytes or not 0 < len(data) <= MAX_JSON_BYTES:
        raise IntakeError("Provide a JSON document of at most 1 MiB")
    try:
        raw = json.loads(data.decode("utf-8"), object_pairs_hook=_object_pairs)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise IntakeError("The document must contain valid UTF-8 JSON") from error
    root = _shape(raw, (
        "type", "direction", "reference", "issued_on", "currency", "supplier", "customer", "lines", "totals", "origin_reference",
    ), "Document")
    if root.get("type") not in ("invoice", "credit_note"):
        raise IntakeError("Replace the document with a purchase or sales invoice")
    fields = _Fields(case_id, document_id)
    try:
        role = fields.read(root, "direction", Direction)
        if role is None:
            raise IntakeError("The invoice needs a purchase or sale direction")
        if expected_role is not None and role != expected_role:
            raise IntakeError(f"Replace this document with a {Direction(expected_role).value} invoice")
        origin = _text(root["origin_reference"]) if root.get("origin_reference") is not None else None
        return Invoice(
            1, str(uuid4()), 1, case_id, client_id, document_id, role,
            fields.read(root, "reference", _text),
            fields.read(root, "issued_on", _date),
            fields.read(root, "currency", _currency),
            fields.party(root, "supplier"),
            fields.party(root, "customer"),
            fields.lines(root.get("lines")),
            fields.totals(root.get("totals", {})),
            tuple(fields.evidence), document_type=root["type"], origin_reference=origin,
        )
    except IntakeError:
        raise
    except (ValueError, TypeError) as error:
        raise IntakeError("Check the invoice direction or date") from error


def plan_intake(request, period, invoices, *, client_id, case_id, assessed=False, intent=None):
    roles = []
    for invoice in invoices:
        if (invoice.client_id, invoice.case_id) != (client_id, case_id):
            raise IntakeError("Invoice belongs to another case")
        roles.append(invoice.direction)
    return _intent(request, period, roles, assessed=assessed, intent=intent)
