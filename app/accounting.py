"""Deterministic fixture policy for TND invoice-derived postings."""

from decimal import Decimal, ROUND_HALF_UP, localcontext

from app.contracts import Direction, ProposedEntry, Totals, VatTotal

MINOR_UNIT = Decimal("0.001")
ZERO = Decimal("0.000")
CHART = {
    "401": "Trade payables",
    "411": "Trade receivables",
    "4456": "Input VAT",
    "4457": "Output VAT",
    "607": "Purchases",
    "707": "Sales",
}
POLICY_VERSION = "demo-tnd-v1"


def compute_totals(lines):
    net_total, vat_total = ZERO, ZERO
    by_rate = {}
    with localcontext() as context:
        context.rounding = ROUND_HALF_UP
        for line in lines:
            if line.quantity is None or line.unit_price is None or line.vat_rate is None:
                raise ValueError("Quantity, unit price, and VAT rate are required")
            discount = line.discount if line.discount is not None else ZERO
            net = (line.quantity * line.unit_price - discount).quantize(MINOR_UNIT)
            vat = (net * line.vat_rate / Decimal(100)).quantize(MINOR_UNIT)
            net_total += net
            vat_total += vat
            by_rate[line.vat_rate] = by_rate.get(line.vat_rate, ZERO) + vat
        breakdown = tuple(VatTotal(rate, value) for rate, value in sorted(by_rate.items()))
        return Totals(net_total, vat_total, net_total + vat_total, breakdown)


def invoice_totals(invoice, lines=None):
    """Credit notes reverse the economic movement; source line values stay intact."""
    totals = compute_totals(invoice.lines if lines is None else lines)
    if invoice.document_type == "credit_note":
        if totals.net >= 0 and totals.vat >= 0 and totals.gross >= 0:
            return Totals(-totals.net, -totals.vat, -totals.gross,
                          tuple(VatTotal(row.rate, -row.value) for row in totals.vat_by_rate))
        if totals.net > 0 or totals.vat > 0 or totals.gross > 0:
            raise ValueError("Credit note has mixed-sign totals")
    return totals


def post_invoice(invoice_token, direction, totals, evidence_ids):
    if direction not in (Direction.PURCHASE, Direction.SALE):
        raise ValueError("Unsupported invoice direction")
    if totals.net is None or totals.vat is None or totals.gross is None:
        raise ValueError("Posting requires complete totals")
    values = (totals.net, totals.vat, totals.gross)
    if (min(values) < 0 < max(values)) or totals.net + totals.vat != totals.gross:
        raise ValueError("Posting requires consistently signed, reconciled totals")
    if direction == Direction.PURCHASE:
        template = "purchase"
        movements = (("607", totals.net, ZERO), ("4456", totals.vat, ZERO), ("401", ZERO, totals.gross))
    else:
        template = "sale"
        movements = (("411", totals.gross, ZERO), ("707", ZERO, totals.net), ("4457", ZERO, totals.vat))
    if totals.gross < 0:
        movements = tuple((code, -credit, -debit) for code, debit, credit in movements)
    return tuple(
        ProposedEntry(invoice_token, template, code, format(debit, "f"), format(credit, "f"), "TND", evidence_ids)
        for code, debit, credit in movements
        if debit or credit
    )
