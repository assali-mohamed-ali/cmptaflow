"""Typed boundaries shared by ingestion, analysis, approvals, and reports."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum


def decimal_from_wire(value: str) -> Decimal:
    if not isinstance(value, str):
        raise ValueError("Decimal values must be strings")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise ValueError("Invalid decimal value") from error
    if not amount.is_finite():
        raise ValueError("Decimal values must be finite")
    return amount


class Direction(StrEnum):
    PURCHASE = "purchase"
    SALE = "sale"


class Observation(StrEnum):
    OBSERVED = "observed"
    UNCERTAIN = "uncertain"
    MISSING = "missing"
    CORRECTED = "corrected"


class AnalysisMode(StrEnum):
    LOCAL = "local"
    CLOUD = "cloud"


@dataclass(frozen=True, slots=True)
class Source:
    case_id: str
    document_id: str
    method: str
    path: str | None = None
    page: int | None = None
    box: tuple[Decimal, Decimal, Decimal, Decimal] | None = None

    def __post_init__(self):
        if bool(self.path) == (self.page is not None):
            raise ValueError("Provide a structured path or a page number")
        if self.page is not None and self.page < 1:
            raise ValueError("Page numbers start at one")
        if self.box is not None and self.page is None:
            raise ValueError("A box requires a page")


@dataclass(frozen=True, slots=True)
class Evidence:
    id: str
    field: str
    source: Source
    status: Observation
    confidence: Decimal | None = None

    def __post_init__(self):
        if self.confidence is not None and not Decimal(0) <= self.confidence <= Decimal(1):
            raise ValueError("Confidence must be between zero and one")


@dataclass(frozen=True, slots=True)
class Identifier:
    kind: str
    value: str


@dataclass(frozen=True, slots=True)
class Party:
    name: str | None
    address: str | None = None
    fiscal_ids: tuple[Identifier, ...] = ()
    bank_ids: tuple[Identifier, ...] = ()


@dataclass(frozen=True, slots=True)
class InvoiceLine:
    id: str
    description: str | None
    quantity: Decimal | None
    unit_price: Decimal | None
    discount: Decimal | None
    net: Decimal | None
    vat_rate: Decimal | None
    vat: Decimal | None
    gross: Decimal | None


@dataclass(frozen=True, slots=True)
class VatTotal:
    rate: Decimal
    value: Decimal


@dataclass(frozen=True, slots=True)
class Totals:
    net: Decimal | None
    vat: Decimal | None
    gross: Decimal | None
    vat_by_rate: tuple[VatTotal, ...] = ()


@dataclass(frozen=True, slots=True)
class Correction:
    field: str
    original: str | None
    revised: str | None
    actor: str
    corrected_at: datetime
    explanation: str


@dataclass(frozen=True, slots=True)
class Invoice:
    schema_version: int
    id: str
    revision: int
    case_id: str
    client_id: str
    document_id: str
    direction: Direction
    reference: str | None
    issued_on: date | None
    currency: str | None
    supplier: Party | None
    customer: Party | None
    lines: tuple[InvoiceLine, ...]
    declared: Totals
    evidence: tuple[Evidence, ...]
    corrections: tuple[Correction, ...] = ()
    document_type: str = "invoice"
    origin_reference: str | None = None

    def __post_init__(self):
        if self.document_type not in ("invoice", "credit_note"):
            raise ValueError("Unsupported document type")
        if self.schema_version != 1 or self.revision < 1:
            raise ValueError("Unsupported schema version or invoice revision")
        for item in self.evidence:
            if (item.source.case_id, item.source.document_id) != (self.case_id, self.document_id):
                raise ValueError("Evidence belongs to another case or document")


@dataclass(frozen=True, slots=True)
class IntentPlan:
    id: str
    purpose: str
    required_roles: tuple[Direction, ...]
    missing_roles: tuple[Direction, ...]
    outputs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ProtectedLine:
    net: str
    vat_rate: str
    vat: str
    gross: str
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ProtectedInvoice:
    token: str
    direction: Direction
    category_code: str
    party_token: str | None
    lines: tuple[ProtectedLine, ...]


@dataclass(frozen=True, slots=True)
class ProtectedFinding:
    code: str
    disposition: str
    invoice_tokens: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ProtectedCase:
    version: int
    task_codes: tuple[str, ...]
    currency: str
    period: str | None
    invoices: tuple[ProtectedInvoice, ...]
    findings: tuple[ProtectedFinding, ...]


@dataclass(frozen=True, slots=True)
class ProposedEntry:
    invoice_token: str
    template_code: str
    account_code: str
    debit: str
    credit: str
    currency: str
    evidence_ids: tuple[str, ...]

    def __post_init__(self):
        debit = decimal_from_wire(self.debit)
        credit = decimal_from_wire(self.credit)
        if not ((debit > 0 and credit == 0) or (credit > 0 and debit == 0)):
            raise ValueError("An entry needs one positive debit or credit")


@dataclass(frozen=True, slots=True)
class SummaryFact:
    metric_code: str
    value: str
    currency: str | None
    invoice_tokens: tuple[str, ...]
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Coverage:
    invoice_token: str
    classification_code: str
    reason_code: str | None
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FindingInterpretation:
    finding_code: str
    interpretation_code: str
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AnalysisResult:
    version: int
    coverage: tuple[Coverage, ...]
    entries: tuple[ProposedEntry, ...]
    summaries: tuple[SummaryFact, ...]
    interpretations: tuple[FindingInterpretation, ...]
    missing_information_codes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AnalysisApproval:
    case_id: str
    actor: str
    mode: AnalysisMode
    digest: str
    destination: str
    model: str
    input_manifest_digest: str
    policy_version: str
    attempt: int
    restore_paths: tuple[str, ...]
    decided_at: datetime


@dataclass(frozen=True, slots=True)
class ReportManifest:
    case_id: str
    revision: int
    workbook_digest: str
    validated_result_digest: str
    approval_digest: str
    audit_cutoff: int


@dataclass(frozen=True, slots=True)
class ReportApproval:
    case_id: str
    revision: int
    workbook_digest: str
    actor: str
    decided_at: datetime
