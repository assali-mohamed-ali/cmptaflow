"""Bounded XML invoice intake for UBL/TEIF and UN/CEFACT CII profiles.

Both profiles normalize into the same :class:`app.contracts.Invoice` record so
downstream verification, privacy, and reporting never need to know which XML
dialect the client sent. Profile-specific source pointers are kept in
``Evidence`` so a reviewer can compare the normalized value with the original.
"""

from datetime import date
from decimal import Decimal
from hashlib import sha256
import re
from typing import ClassVar
from uuid import uuid4

from defusedxml import ElementTree as DefusedET
from defusedxml.common import DefusedXmlException
from xml.etree.ElementTree import ParseError

from app.contracts import (
    Direction, Evidence, Identifier, Invoice, InvoiceLine, Observation, Party,
    Source, Totals, VatTotal,
)
from app.ingestion import IntakeError, MAX_LINES, _amount, _currency, _date, _text

MAX_XML_BYTES = 1024 * 1024
MAX_ELEMENTS = 20_000
MAX_DEPTH = 64

UBL_INVOICE_NS = "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
UBL_BASIC_NS = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
UBL_AGGREGATE_NS = "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
CII_NS = "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
CII_RAM_NS = "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
CII_UDT_NS = "urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100"

ZERO = Decimal("0.000")


def _xml_text(value):
    if value is None:
        raise IntakeError("A text field is blank, invalid, or too long")
    return _text(value.strip())


def _xml_amount(value):
    if value is None:
        raise IntakeError("Use a nonnegative decimal string with up to six decimal places")
    return _amount(value.strip())


def _xml_date(value):
    if value is None:
        raise IntakeError("Use an invoice date in YYYY-MM-DD format")
    return _date(value.strip())


def _xml_currency(value):
    if value is None:
        raise IntakeError("The demo supports one reporting currency, TND")
    return _currency(_xml_text(value))


def _bounded(root):
    elements = 0
    stack = [(root, 1)]
    while stack:
        node, depth = stack.pop()
        elements += 1
        if elements > MAX_ELEMENTS:
            raise IntakeError("The XML document contains too many elements")
        if depth > MAX_DEPTH:
            raise IntakeError("The XML document is nested too deeply")
        stack.extend((child, depth + 1) for child in node)


class _Reader:
    """Read one field, record its status, and build source-scoped evidence."""

    def __init__(self, profile, *, case_id, client_id, document_id):
        self.profile = profile
        self.case_id = case_id
        self.client_id = client_id
        self.document_id = document_id
        self.namespaces = profile.namespaces
        self.evidence = []

    def observe(self, field, path, status):
        source_path = f"{self.profile.name}:{self.profile.root_name}/{path}"
        self.evidence.append(Evidence(
            sha256(f"{self.document_id}:{source_path}:{field}".encode()).hexdigest(),
            field,
            Source(self.case_id, self.document_id, "xml", path=source_path),
            status,
        ))

    def element(self, node, path, field, *, required=False, label=None, source_path=None):
        source = source_path or path
        found = node.find(path, self.namespaces)
        if found is None:
            self.observe(field, source, Observation.MISSING)
            if required:
                raise IntakeError(f"The XML invoice is missing {label or field}")
            return None
        self.observe(field, source, Observation.OBSERVED)
        return found

    def read(
        self, node, path, field, parse, *, required=False, label=None,
        source_path=None, missing=None,
    ):
        element = node.find(path, self.namespaces)
        source = source_path or path
        if element is None:
            self.observe(field, source, Observation.MISSING)
            if required:
                raise IntakeError(f"The XML invoice is missing {label or field}")
            return missing
        value = parse(element.text)
        self.observe(field, source, Observation.OBSERVED)
        return value

    def nodes(self, node, path, field, *, minimum=1, label=None):
        found = node.findall(path, self.namespaces)
        self.observe(field, path, Observation.OBSERVED if found else Observation.MISSING)
        if len(found) < minimum:
            raise IntakeError(f"The XML invoice is missing {label or field}")
        if len(found) > MAX_LINES:
            raise IntakeError(f"Provide between one and {MAX_LINES} invoice lines")
        return tuple(found)

    def invoice(self, direction, reference, issued_on, currency, supplier, customer, lines, totals):
        return Invoice(
            1, str(uuid4()), 1, self.case_id, self.client_id, self.document_id, direction,
            reference, issued_on, currency, supplier, customer, lines, totals, tuple(self.evidence),
        )


def _derived_gross(reader, net, vat, base, field):
    if net is None or vat is None:
        reader.observe(f"{field}/gross", f"{base}/@computed(net+vat)", Observation.MISSING)
        return None
    reader.observe(f"{field}/gross", f"{base}/@computed(net+vat)", Observation.OBSERVED)
    return net + vat


class _UblProfile:
    name = "ubl"
    root_namespace = UBL_INVOICE_NS
    root_name = "Invoice"
    namespaces: ClassVar[dict[str, str]] = {"cbc": UBL_BASIC_NS, "cac": UBL_AGGREGATE_NS}

    def matches(self, root):
        return root.tag == f"{{{self.root_namespace}}}{self.root_name}"

    def normalize(self, root, reader, direction):
        reference = reader.read(root, "cbc:ID", "/reference", _xml_text, required=True, label="an invoice reference")
        issued_on = reader.read(root, "cbc:IssueDate", "/issued_on", _xml_date, required=True, label="an issue date")
        currency = reader.read(
            root, "cbc:DocumentCurrencyCode", "/currency", _xml_currency,
            required=True, label="a TND currency code",
        )
        supplier = self.party(root, reader, "cac:AccountingSupplierParty/cac:Party", "/supplier")
        customer = self.party(root, reader, "cac:AccountingCustomerParty/cac:Party", "/customer")
        lines = tuple(
            self.line(reader, node, index)
            for index, node in enumerate(reader.nodes(root, "cac:InvoiceLine", "/lines", label="invoice lines"))
        )
        totals = self.totals(root, reader)
        return reader.invoice(direction, reference, issued_on, currency, supplier, customer, lines, totals)

    def party(self, root, reader, path, field, *, required=True):
        node = reader.element(root, path, field, required=required, label="a supplier or customer")
        if node is None:
            return None
        name_path = f"{path}/cac:PartyName/cbc:Name"
        address_path = f"{path}/cac:PostalAddress/cbc:StreetName"
        fiscal_path = f"{path}/cac:PartyTaxScheme/cbc:CompanyID"
        bank_path = f"{path}/cac:PartyIdentification/cbc:ID"
        name = reader.read(node, "cac:PartyName/cbc:Name", f"{field}/name", _xml_text, required=True,
                           label="a party name", source_path=name_path)
        address = reader.read(node, "cac:PostalAddress/cbc:StreetName", f"{field}/address", _xml_text,
                              source_path=address_path)
        fiscal = reader.read(node, "cac:PartyTaxScheme/cbc:CompanyID", f"{field}/fiscal_id", _xml_text,
                             source_path=fiscal_path)
        bank = reader.read(node, "cac:PartyIdentification/cbc:ID", f"{field}/bank_account", _xml_text,
                           source_path=bank_path)
        return Party(
            name, address,
            (Identifier("fiscal_id", fiscal),) if fiscal is not None else (),
            (Identifier("bank_account", bank),) if bank is not None else (),
        )

    def line(self, reader, node, index):
        base = f"cac:InvoiceLine[{index + 1}]"
        field = f"/lines/{index}"
        description = reader.read(node, "cac:Item/cbc:Name", f"{field}/description", _xml_text,
                                  source_path=f"{base}/cac:Item/cbc:Name")
        quantity = reader.read(node, "cbc:InvoicedQuantity", f"{field}/quantity", _xml_amount,
                               source_path=f"{base}/cbc:InvoicedQuantity")
        unit_price = reader.read(node, "cac:Price/cbc:PriceAmount", f"{field}/unit_price", _xml_amount,
                                 source_path=f"{base}/cac:Price/cbc:PriceAmount")
        discount = ZERO
        for allowance_index, allowance in enumerate(node.findall("cac:AllowanceCharge", reader.namespaces)):
            indicator = allowance.findtext("cbc:ChargeIndicator", default="", namespaces=reader.namespaces)
            amount = allowance.find("cbc:Amount", reader.namespaces)
            if (indicator or "").strip().lower() != "false" or amount is None:
                continue
            discount = _xml_amount(amount.text)
            reader.observe(
                f"{field}/discount",
                f"{base}/cac:AllowanceCharge[{allowance_index + 1}]/cbc:Amount",
                Observation.OBSERVED,
            )
            break
        else:
            reader.observe(f"{field}/discount", f"{base}/cac:AllowanceCharge/cbc:Amount", Observation.MISSING)
        net = reader.read(node, "cbc:LineExtensionAmount", f"{field}/net", _xml_amount,
                          required=True, label="a line net amount", source_path=f"{base}/cbc:LineExtensionAmount")
        rate = reader.read(node, "cac:Item/cac:ClassifiedTaxCategory/cbc:Percent", f"{field}/vat_rate", _xml_amount,
                           required=True, label="a line VAT rate",
                           source_path=f"{base}/cac:Item/cac:ClassifiedTaxCategory/cbc:Percent")
        vat = reader.read(node, "cac:TaxTotal/cbc:TaxAmount", f"{field}/vat", _xml_amount,
                          required=True, label="a line VAT amount", source_path=f"{base}/cac:TaxTotal/cbc:TaxAmount")
        gross = _derived_gross(reader, net, vat, base, field)
        return InvoiceLine(f"line-{index + 1}", description, quantity, unit_price, discount, net, rate, vat, gross)

    def totals(self, root, reader):
        net = reader.read(root, "cac:LegalMonetaryTotal/cbc:TaxExclusiveAmount", "/totals/net", _xml_amount,
                          required=True, label="a net total",
                          source_path="cac:LegalMonetaryTotal/cbc:TaxExclusiveAmount")
        vat = reader.read(root, "cac:TaxTotal/cbc:TaxAmount", "/totals/vat", _xml_amount,
                          required=True, label="a VAT total", source_path="cac:TaxTotal/cbc:TaxAmount")
        gross = reader.read(root, "cac:LegalMonetaryTotal/cbc:TaxInclusiveAmount", "/totals/gross", _xml_amount,
                            required=True, label="a gross total",
                            source_path="cac:LegalMonetaryTotal/cbc:TaxInclusiveAmount")
        breakdown = []
        for index, row in enumerate(root.findall("cac:TaxTotal/cac:TaxSubtotal", reader.namespaces)):
            base = f"cac:TaxTotal/cac:TaxSubtotal[{index + 1}]"
            field = f"/totals/vat_by_rate/{index}"
            rate = reader.read(row, "cac:TaxCategory/cbc:Percent", f"{field}/rate", _xml_amount,
                               required=True, label="a VAT rate",
                               source_path=f"{base}/cac:TaxCategory/cbc:Percent")
            value = reader.read(row, "cbc:TaxAmount", f"{field}/value", _xml_amount,
                                required=True, label="a VAT amount", source_path=f"{base}/cbc:TaxAmount")
            breakdown.append(VatTotal(rate, value))
        if len({item.rate for item in breakdown}) != len(breakdown):
            raise IntakeError("VAT breakdown contains repeated rates")
        return Totals(net, vat, gross, tuple(breakdown))


class _CiiProfile:
    name = "cii"
    root_namespace = CII_NS
    root_name = "CrossIndustryInvoice"
    namespaces: ClassVar[dict[str, str]] = {"rsm": CII_NS, "ram": CII_RAM_NS, "udt": CII_UDT_NS}
    agreement: ClassVar[str] = "rsm:SupplyChainTradeTransaction/ram:ApplicableHeaderTradeAgreement"
    settlement: ClassVar[str] = "rsm:SupplyChainTradeTransaction/ram:ApplicableHeaderTradeSettlement"

    def matches(self, root):
        return root.tag == f"{{{self.root_namespace}}}{self.root_name}"

    def party(self, root, reader, path, field, *, required=True):
        node = reader.element(root, path, field, required=required, label="a supplier or customer")
        if node is None:
            return None
        name_path = f"{path}/ram:Name"
        address_path = f"{path}/ram:PostalTradeAddress/ram:LineOne"
        fiscal_path = f"{path}/ram:SpecifiedTaxRegistration/ram:ID"
        name = reader.read(node, "ram:Name", f"{field}/name", _xml_text, required=True,
                           label="a party name", source_path=name_path)
        address = reader.read(node, "ram:PostalTradeAddress/ram:LineOne", f"{field}/address", _xml_text,
                              source_path=address_path)
        fiscal = reader.read(node, "ram:SpecifiedTaxRegistration/ram:ID", f"{field}/fiscal_id", _xml_text,
                             source_path=fiscal_path)
        return Party(
            name, address,
            (Identifier("fiscal_id", fiscal),) if fiscal is not None else (),
        )

    def normalize(self, root, reader, direction):
        reference = reader.read(root, "rsm:ExchangedDocument/ram:ID", "/reference", _xml_text,
                                required=True, label="an invoice reference",
                                source_path="rsm:ExchangedDocument/ram:ID")
        issued_on = self.issued_on(root, reader)
        currency = reader.read(
            root, f"{self.settlement}/ram:InvoiceCurrencyCode", "/currency", _xml_currency,
            required=True, label="a TND currency code",
            source_path=f"{self.settlement}/ram:InvoiceCurrencyCode",
        )
        supplier = self.party(
            root, reader, f"{self.agreement}/ram:SellerTradeParty", "/supplier",
        )
        customer = self.party(
            root, reader, f"{self.agreement}/ram:BuyerTradeParty", "/customer",
        )
        line_path = "rsm:SupplyChainTradeTransaction/ram:IncludedSupplyChainTradeLineItem"
        lines = tuple(
            self.line(reader, node, index)
            for index, node in enumerate(reader.nodes(root, line_path, "/lines", label="invoice lines"))
        )
        totals = self.totals(root, reader)
        return reader.invoice(direction, reference, issued_on, currency, supplier, customer, lines, totals)

    def issued_on(self, root, reader):
        path = "rsm:ExchangedDocument/ram:IssueDateTime/udt:DateTimeString"
        element = reader.element(root, path, "/issued_on", required=True, label="an issue date", source_path=path)
        if element is None:
            return None
        if element.get("format") != "102":
            raise IntakeError("Use a CII issue date with the 102 (CCYYMMDD) format")
        value = _xml_text(element.text)
        if not re.fullmatch(r"[0-9]{8}", value):
            raise IntakeError("Use a CII issue date in CCYYMMDD format")
        try:
            return date(int(value[:4]), int(value[4:6]), int(value[6:]))
        except ValueError as error:
            raise IntakeError("Check the XML invoice issue date") from error

    def vat_tax(self, node, base, reader):
        fallback = None
        if node is None:
            return None, f"{base}/ram:ApplicableTradeTax"
        for index, tax in enumerate(node.findall("ram:ApplicableTradeTax", reader.namespaces)):
            path = f"{base}/ram:ApplicableTradeTax[{index + 1}]"
            code = (tax.findtext("ram:TypeCode", default="", namespaces=reader.namespaces) or "").strip().upper()
            if code == "VAT":
                return tax, path
            if not code and fallback is None:
                fallback = (tax, path)
        return fallback if fallback is not None else (None, f"{base}/ram:ApplicableTradeTax")

    def line(self, reader, node, index):
        base = f"rsm:SupplyChainTradeTransaction/ram:IncludedSupplyChainTradeLineItem[{index + 1}]"
        field = f"/lines/{index}"
        description = reader.read(node, "ram:SpecifiedTradeProduct/ram:Name", f"{field}/description", _xml_text,
                                  source_path=f"{base}/ram:SpecifiedTradeProduct/ram:Name")
        quantity = reader.read(node, "ram:SpecifiedLineTradeDelivery/ram:BilledQuantity", f"{field}/quantity",
                               _xml_amount, source_path=f"{base}/ram:SpecifiedLineTradeDelivery/ram:BilledQuantity")
        unit_price = reader.read(
            node, "ram:SpecifiedLineTradeAgreement/ram:GrossPriceProductTradePrice/ram:ChargeAmount",
            f"{field}/unit_price", _xml_amount,
            source_path=f"{base}/ram:SpecifiedLineTradeAgreement/ram:GrossPriceProductTradePrice/ram:ChargeAmount",
        )
        discount = reader.read(
            node,
            "ram:SpecifiedLineTradeAgreement/ram:GrossPriceProductTradePrice/"
            "ram:AppliedTradeAllowanceCharge/ram:ActualAmount",
            f"{field}/discount", _xml_amount, missing=ZERO,
            source_path=f"{base}/ram:SpecifiedLineTradeAgreement/ram:GrossPriceProductTradePrice/"
                        "ram:AppliedTradeAllowanceCharge/ram:ActualAmount",
        )
        net = reader.read(
            node, "ram:SpecifiedLineTradeSettlement/ram:SpecifiedTradeSettlementLineMonetarySummation/ram:LineTotalAmount",
            f"{field}/net", _xml_amount, required=True, label="a line net amount",
            source_path=f"{base}/ram:SpecifiedLineTradeSettlement/"
                        "ram:SpecifiedTradeSettlementLineMonetarySummation/ram:LineTotalAmount",
        )
        settlement = f"{base}/ram:SpecifiedLineTradeSettlement"
        tax, tax_base = self.vat_tax(node.find("ram:SpecifiedLineTradeSettlement", reader.namespaces), settlement, reader)
        if tax is None:
            reader.observe(f"{field}/vat_rate", f"{tax_base}/ram:RateApplicablePercent", Observation.MISSING)
            reader.observe(f"{field}/vat", f"{tax_base}/ram:CalculatedAmount", Observation.MISSING)
            raise IntakeError("The XML invoice is missing a line VAT rate")
        rate = reader.read(tax, "ram:RateApplicablePercent", f"{field}/vat_rate", _xml_amount,
                           required=True, label="a line VAT rate",
                           source_path=f"{tax_base}/ram:RateApplicablePercent")
        vat = reader.read(tax, "ram:CalculatedAmount", f"{field}/vat", _xml_amount,
                          required=True, label="a line VAT amount", source_path=f"{tax_base}/ram:CalculatedAmount")
        gross = _derived_gross(reader, net, vat, base, field)
        return InvoiceLine(f"line-{index + 1}", description, quantity, unit_price, discount, net, rate, vat, gross)

    def totals(self, root, reader):
        base = f"{self.settlement}/ram:SpecifiedTradeSettlementHeaderMonetarySummation"
        net = reader.read(root, f"{base}/ram:LineTotalAmount", "/totals/net", _xml_amount,
                          required=True, label="a net total",
                          source_path=f"{base}/ram:LineTotalAmount")
        vat = self.vat_total(root, reader, base)
        gross = reader.read(root, f"{base}/ram:GrandTotalAmount", "/totals/gross", _xml_amount,
                            required=True, label="a gross total",
                            source_path=f"{base}/ram:GrandTotalAmount")
        breakdown = []
        tax_path = f"{self.settlement}/ram:ApplicableTradeTax"
        for index, tax in enumerate(root.findall(tax_path, reader.namespaces)):
            code = (tax.findtext("ram:TypeCode", default="", namespaces=reader.namespaces) or "").strip().upper()
            if code and code != "VAT":
                continue
            field = f"/totals/vat_by_rate/{len(breakdown)}"
            row_base = f"{tax_path}[{index + 1}]"
            rate = reader.read(tax, "ram:RateApplicablePercent", f"{field}/rate", _xml_amount,
                               required=True, label="a VAT rate",
                               source_path=f"{row_base}/ram:RateApplicablePercent")
            value = reader.read(tax, "ram:CalculatedAmount", f"{field}/value", _xml_amount,
                                required=True, label="a VAT amount",
                                source_path=f"{row_base}/ram:CalculatedAmount")
            breakdown.append(VatTotal(rate, value))
        if len({item.rate for item in breakdown}) != len(breakdown):
            raise IntakeError("VAT breakdown contains repeated rates")
        return Totals(net, vat, gross, tuple(breakdown))

    def vat_total(self, root, reader, base):
        elements = root.findall(f"{base}/ram:TaxTotalAmount", reader.namespaces)
        for index, element in enumerate(elements):
            if element.get("currencyID") in (None, "", "TND"):
                value = _xml_amount(element.text)
                reader.observe("/totals/vat", f"{base}/ram:TaxTotalAmount[{index + 1}]", Observation.OBSERVED)
                return value
        reader.observe("/totals/vat", f"{base}/ram:TaxTotalAmount", Observation.MISSING)
        raise IntakeError("The XML invoice is missing a TND VAT total")


_PROFILES = (_UblProfile(), _CiiProfile())


def _parse_xml(data):

    if type(data) is not bytes or not 0 < len(data) <= MAX_XML_BYTES:
        raise IntakeError("Provide an XML document of at most 1 MiB")
    try:
        root = DefusedET.fromstring(data, forbid_dtd=True)
    except (DefusedXmlException, ParseError, UnicodeError, ValueError, RecursionError) as error:
        raise IntakeError("The document must contain safe XML without DTD or entities") from error
    _bounded(root)
    return root


def _normalize_xml(root, *, case_id, client_id, document_id, expected_role=None):
    profile = next((candidate for candidate in _PROFILES if candidate.matches(root)), None)
    if profile is None:
        raise IntakeError("Provide a supported UBL or CII XML invoice")
    try:
        direction = expected_role if isinstance(expected_role, Direction) else Direction(expected_role)
    except (TypeError, ValueError) as error:
        raise IntakeError("Choose the purchase or sale role for the XML invoice") from error
    reader = _Reader(profile, case_id=case_id, client_id=client_id, document_id=document_id)
    try:
        return profile.normalize(root, reader, direction)
    except IntakeError:
        raise
    except (TypeError, ValueError) as error:
        raise IntakeError("Check the XML invoice values") from error


def ingest_xml(data, *, case_id, client_id, document_id, expected_role=None):
    """Normalize a bounded UBL/TEIF or CII invoice using the chosen upload role."""
    return _normalize_xml(
        _parse_xml(data), case_id=case_id, client_id=client_id, document_id=document_id,
        expected_role=expected_role,
    )
