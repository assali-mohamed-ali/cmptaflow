"""Build the provisional seven-sheet workbook from validated accounting results."""

from collections import defaultdict
from decimal import Decimal
from io import BytesIO
import re

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

from app.accounting import CHART


SHEETS = ("Overview", "Verified invoices", "Journal", "Ledger", "Trial balance", "Statements", "Findings and audit")
CONTROL_CHARACTERS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
TND_FORMAT = '#,##0.000;[Red](#,##0.000);0.000'


def _append(sheet, values):
    row = sheet.max_row + 1
    for index, value in enumerate(values, 1):
        cell = sheet.cell(row, index)
        if isinstance(value, str):
            cell.value = CONTROL_CHARACTERS.sub("", value)
            cell.data_type = "s"
        else:
            cell.value = value
        if isinstance(value, Decimal):
            cell.number_format = TND_FORMAT


def _headings(sheet, names):
    for index, name in enumerate(names, 1):
        cell = sheet.cell(1, index, name)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="235749")
        sheet.column_dimensions[cell.column_letter].width = max(20, min(44, len(name) + 6))
    sheet.freeze_panes = "A2"


def build_workbook(*, period, analysis, expected, references, findings, decisions, audit, restored=None):
    workbook = Workbook()
    workbook.remove(workbook.active)
    overview, invoices, journal, ledger, trial, statements, history = (
        workbook.create_sheet(name) for name in SHEETS
    )
    _headings(overview, ("Indicateur", "Valeur"))
    _append(overview, ("Période comptable", period))
    _append(overview, ("Statut", "Provisoire · Soldes d’ouverture et livres auxiliaires requis"))
    _append(overview, ("Factures exclues", sum(item.exclusion_reason is not None for item in expected)))
    for summary in analysis.summaries:
        _append(overview, (summary.metric_code, Decimal(summary.value)))

    restored = restored or {}
    fields = sorted({field for values in restored.values() for field in values if field != "reference"})
    _headings(invoices, ("Facture", "Sens", "Disposition", "HT TND", "TVA TND", "TTC TND", "Preuves",
                         *(field.replace("_", " ").capitalize() for field in fields)))
    for item in expected:
        amounts = (item.totals.net, item.totals.vat, item.totals.gross) if item.exclusion_reason is None else (None, None, None)
        extra = [restored.get(item.token, {}).get(field) for field in fields]
        _append(invoices, (
            references[item.token], item.direction, item.exclusion_reason or "included", *amounts, ", ".join(item.evidence_ids),
            *(", ".join(value) if isinstance(value, list) else value for value in extra),
        ))

    _headings(journal, ("Facture", "Compte", "Débit TND", "Crédit TND", "Preuves"))
    _headings(ledger, ("Compte", "Facture", "Débit TND", "Crédit TND", "Solde des mouvements TND"))
    _headings(trial, ("Compte", "Libellé", "Débit TND", "Crédit TND", "Mouvement net TND"))
    account_totals = defaultdict(lambda: [Decimal(0), Decimal(0)])
    for entry in analysis.entries:
        _append(journal, (
            references[entry.invoice_token], entry.account_code, Decimal(entry.debit),
            Decimal(entry.credit), ", ".join(entry.evidence_ids),
        ))
    for entry in sorted(analysis.entries, key=lambda item: item.account_code):
        debit, credit = Decimal(entry.debit), Decimal(entry.credit)
        balance = account_totals[entry.account_code]
        balance[0] += debit
        balance[1] += credit
        _append(ledger, (entry.account_code, references[entry.invoice_token], debit, credit, balance[0] - balance[1]))
    for code, (debits, credits) in sorted(account_totals.items()):
        _append(trial, (code, CHART[code], debits, credits, debits - credits))
    debit_total = sum((row[0] for row in account_totals.values()), Decimal(0))
    credit_total = sum((row[1] for row in account_totals.values()), Decimal(0))
    if debit_total != credit_total:
        raise ValueError("The workbook journal is not balanced")
    _append(trial, ("Total", None, debit_total, credit_total, debit_total - credit_total))

    _headings(statements, ("État", "Indicateur", "Valeur"))
    _append(statements, ("Bilan", "Périmètre", "Soldes d’ouverture et livres auxiliaires requis"))
    sales = sum((item.totals.net for item in expected if item.direction == "sale" and item.exclusion_reason is None), Decimal(0))
    purchases = sum((item.totals.net for item in expected if item.direction == "purchase" and item.exclusion_reason is None), Decimal(0))
    _append(statements, ("Compte de résultat", "Produits facturés TND", sales))
    _append(statements, ("Compte de résultat", "Achats facturés TND", purchases))
    _append(statements, ("Compte de résultat", "Résultat sur factures TND", sales - purchases))
    _append(statements, ("TVA", "TVA déductible TND", (account_totals["4456"][0] - account_totals["4456"][1])))
    _append(statements, ("TVA", "TVA collectée TND", (account_totals["4457"][1] - account_totals["4457"][0])))

    _append(statements, ("TVA", "TVA nette TND", (account_totals["4457"][1] - account_totals["4457"][0]) - (account_totals["4456"][0] - account_totals["4456"][1])))

    _headings(history, ("Type", "Événement ou règle", "Statut", "Référence ou empreinte", "Date et heure", "Preuves"))
    resolved = {value.finding_id: value for value in decisions}
    for finding in findings:
        _append(history, (
            "Finding", finding.rule, resolved[finding.id].decision, finding.risk, None, ", ".join(finding.evidence_ids),
        ))
    for event in audit:
        _append(history, ("Audit", event["event"], event["version"], event["digest"], event["at"], None))
    for sheet in workbook:
        sheet.auto_filter.ref = sheet.dimensions
        for column in sheet.columns:
            width = max(len(str(cell.value or "")) for cell in column)
            sheet.column_dimensions[column[0].column_letter].width = min(54, max(18, width + 3))
            for cell in column[1:]:
                if isinstance(cell.value, str) and len(cell.value) > 50:
                    cell.alignment = Alignment(wrap_text=True, vertical="top")
    for cell in trial[trial.max_row]:
        cell.font = Font(bold=True, color="173B31")
        cell.fill = PatternFill("solid", fgColor="DCEDE3")
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def preview_workbook(payload):
    workbook = load_workbook(BytesIO(payload), read_only=True)
    try:
        if tuple(workbook.sheetnames) != SHEETS:
            raise ValueError("Unexpected workbook sheets")
        result = []
        for sheet in workbook:
            rows = []
            for index, row in enumerate(sheet.rows):
                if any(cell.data_type == "f" for cell in row):
                    raise ValueError("Workbooks must contain only data cells")
                if index < 20:
                    rows.append([cell.value for cell in row])
            result.append({"name": sheet.title, "rows": rows, "truncated": sheet.max_row > 20})
        return result
    finally:
        workbook.close()

def preview_sheet(payload, sheet_index, page, size, query=""):
    if any(type(value) is not int for value in (sheet_index, page, size)) or not isinstance(query, str):
        raise ValueError("Paramètres de feuille invalides")
    if not 0 <= sheet_index < len(SHEETS) or page < 1 or size not in (20, 50, 100) or len(query) > 128:
        raise ValueError("Pagination de feuille invalide")
    workbook = load_workbook(BytesIO(payload), read_only=True)
    try:
        sheet = workbook[SHEETS[sheet_index]]
        if query:
            needle = query.casefold()
            count = 0
            rows = []
            for row in sheet.iter_rows(min_row=2, values_only=True):
                if any(needle in str(value).casefold() for value in row if value is not None):
                    if (page - 1) * size <= count < page * size:
                        rows.append(row)
                    count += 1
            if page > max(1, (count + size - 1) // size):
                raise ValueError("Page de feuille indisponible")
            return {"rows": rows, "count": count, "page": page}
        count = max(0, sheet.max_row - 1)
        start = 2 + (page - 1) * size
        if page > max(1, (count + size - 1) // size):
            raise ValueError("Page de feuille indisponible")
        rows = sheet.iter_rows(min_row=start, max_row=min(sheet.max_row, start + size - 1), values_only=True)
        return {"rows": list(rows) if count else [], "count": count, "page": page}
    finally:
        workbook.close()
