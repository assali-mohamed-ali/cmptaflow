"""Measure end-to-end extraction on synthetic invoices. The fixture set is deliberately small."""

import argparse
from collections import defaultdict
from decimal import Decimal
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from PIL import Image, ImageDraw, ImageEnhance, ImageFont, features

from app.document_formats import ingest_document
from app.ingestion import IntakeError
from scripts.render_invoice_fixtures import generate


def expected(reference, date, supplier, net, vat, gross, *, fiscal=None, lines=1):
    return {"reference": reference, "date": date, "supplier": supplier, "net": Decimal(net),
            "vat": Decimal(vat), "gross": Decimal(gross), "line_count": lines, **({"fiscal": fiscal} if fiscal else {})}


def cases(folder, font):
    generate(folder)
    purchase = expected("DEMO-DOC-001", "2026-12-01", "Synthetic Paper Supplier", "100", "19", "119")
    sale = expected("DEMO-DOC-002", "2026-12-02", "Synthetic Demo Client", "200", "38", "238")
    for name, category, kind, role, truth in (
        ("native-purchase.pdf", "PDF natif", "pdf", "purchase", purchase),
        ("scan-purchase.pdf", "PDF scanné", "pdf", "purchase", purchase),
        ("image-purchase.png", "PNG anglais", "image", "purchase", purchase),
        ("image-sale.jpg", "JPEG français", "image", "sale", sale),
    ):
        yield name, category, (folder / name).read_bytes(), kind, role, truth
    with Image.open(folder / "image-sale.jpg") as image:
        for name, adj in (
            ("français contraste faible", ImageEnhance.Contrast(image).enhance(.26)),
            ("français inclinaison 3°", image.rotate(3, fillcolor="white")),
        ):
            destination = folder / (name + ".png")
            adj.save(destination)
            yield name, "PNG dégradé", destination.read_bytes(), "image", "sale", sale
    if not features.check_feature("raqm"):
        raise RuntimeError("Pillow with RAQM is required to render the benchmark Arabic labels")
    image = Image.new("RGB", (1250, 1500), "white")
    draw = ImageDraw.Draw(image)
    typeface = ImageFont.truetype(str(font), 36)
    fields = [
        "رقم الفاتورة: SYN-AR-017", "التاريخ: 2026-12-03", "العملة: TND", "المورد: المورد الاصطناعي",
        "المعرف الجبائي للمورد: SYN-FISC-017", "المجموع دون الاداء: ١٠٠٫٠٠٠",
        "الاداء على القيمة المضافة: ١٩٫٠٠٠", "المجموع مع الاداء: ١١٩٫٠٠٠",
    ]
    for index, line in enumerate(fields):
        draw.text((1150, 45 + index * 70), line, font=typeface, fill="black", anchor="ra", direction="rtl")
    for index, (label, value) in enumerate((
        ("Document", "Achat"), ("Article", "Produit"), ("Quantite", "1"), ("Prix unitaire", "100.000"),
        ("Ligne 1 HT", "100.000"), ("Taux TVA", "19"), ("Ligne 1 TVA", "19.000"), ("Ligne 1 TTC", "119.000"),
    )):
        draw.text((45, 650 + index * 65), f"{label}: {value}", font=typeface, fill="black")
    arabic = folder / "arabic.png"
    image.save(arabic)
    yield "arabe et français", "PNG bilingue", arabic.read_bytes(), "image", "purchase", expected(
        "SYN-AR-017", "2026-12-03", "المورد الاصطناعي", "100", "19", "119", fiscal="SYN-FISC-017",
    )
    root = Path(__file__).resolve().parents[1] / "fixtures"
    raw = json.loads((root / "purchase-invoice.json").read_bytes())
    raw["reference"] = "MULTI-DEC-001"
    raw["lines"] *= 2
    raw["totals"] = {"net": "200.000", "vat": "38.000", "gross": "238.000",
                     "vat_by_rate": [{"rate": "19", "value": "38.000"}]}
    yield "deux lignes", "JSON", json.dumps(raw).encode(), "json", "purchase", expected(
        raw["reference"], "2026-12-01", raw["supplier"]["name"], "200", "38", "238", fiscal=raw["supplier"]["fiscal_id"], lines=2,
    )


def run_case(sample):
    name, category, body, kind, role, truth = sample
    start = perf_counter()
    try:
        invoice, _ = ingest_document(body, kind, case_id="benchmark", client_id="synthetic",
                                     document_id="benchmark-invoice", expected_role=role)
    except IntakeError:
        return name, category, (0, len(truth), 0, True, perf_counter() - start), list(truth)
    actual = {
        "reference": invoice.reference, "date": invoice.issued_on.isoformat() if invoice.issued_on else None,
        "supplier": invoice.supplier.name if invoice.supplier else None, "line_count": len(invoice.lines),
        "fiscal": next((item.value for item in invoice.supplier.fiscal_ids), None) if invoice.supplier else None,
        **{amount: getattr(invoice.declared, amount) for amount in ("net", "vat", "gross")},
    }
    correct = sum(actual[key] == value for key, value in truth.items())
    missing = sum(actual[key] is None for key in truth)
    return name, category, (correct, missing, len(truth) - correct - missing, False, perf_counter() - start), [
        key for key, value in truth.items() if actual[key] != value
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--font", type=Path, required=True, help="Local Arabic-capable TrueType font")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    groups = defaultdict(list)
    failures = []
    with TemporaryDirectory() as directory:
        for sample in cases(Path(directory), args.font):
            name, category, result, fields = run_case(sample)
            groups[category].append(result)
            if fields:
                failures.append(f"- {name} · {', '.join(fields)}")
    lines = [
        "# Benchmark d’extraction ComptaFlow", "",
        "Factures synthétiques. Les champs sont comparés aux valeurs attendues. Les valeurs d’une pièce rejetée comptent comme manquantes.",
        "", "| Type | Pièces | Exact | Manquant | Incorrect | Rejet | Latence médiane |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    groups["Ensemble"] = [row for collection in groups.values() for row in collection]
    for name, rows in groups.items():
        exact, missing, incorrect, rejected, elapsed = zip(*rows, strict=True)
        total = sum(exact) + sum(missing) + sum(incorrect)
        lines.append(f"| {name} | {len(rows)} | {sum(exact)}/{total} ({sum(exact)/total:.1%}) | "
                     f"{sum(missing)/total:.1%} | {sum(incorrect)/total:.1%} | {sum(rejected)}/{len(rows)} | {median(elapsed):.2f} s |")
    if failures:
        lines.extend(["", "## Écarts observés", "", *failures])
    lines.extend(["", "Ce petit jeu synthétique sert à détecter des régressions. Les taux ne démontrent pas les objectifs sur des factures réelles."])
    report = "\n".join(lines) + "\n"
    if args.output:
        args.output.write_text(report, encoding="utf-8", newline="\n")
    print(report)


if __name__ == "__main__":
    main()
