"""Held-out synthetic OCR evaluation with independent seeded development and evaluation sets."""
import argparse
from collections import Counter
from decimal import Decimal
from io import BytesIO
from pathlib import Path
import random
from statistics import median, quantiles
from time import perf_counter

from PIL import Image, ImageDraw, ImageFont
from app.document_formats import ingest_document
from app.ingestion import IntakeError


def sample(index, rng, font):
    net = Decimal(rng.randint(1000, 500000)) / 1000
    rate = rng.choice([7, 13, 19])
    vat = (net * rate / 100).quantize(Decimal(".001"))
    ref = f"SYN-{rng.randint(100000, 999999)}"
    day = f"2026-12-{rng.randint(1, 28):02}"
    fiscal = f"SYN-{index:05}"
    expected = dict(reference=ref, date=day, fiscal=fiscal, supplier="Papeterie Atlas",
                    net=net, vat=vat, gross=net + vat, lines=[("Papier", Decimal(1), net, net, rate, vat, net + vat)])
    rows = [("Document", "Achat"), ("Facture", ref), ("Date", day), ("Devise", "TND"),
            ("Fournisseur", expected["supplier"]), ("Supplier fiscal ID", fiscal),
            ("Article", "Papier"), ("Quantite", "1"), ("Prix unitaire", net),
            ("Ligne HT", net), ("Taux TVA", rate), ("Ligne TVA", vat), ("Ligne TTC", net + vat)]
    if index % 4 == 0:
        second_rate = 7 if rate != 7 else 19
        second_net = Decimal(rng.randint(10, 100))
        second_vat = second_net * second_rate / 100
        second = ("Carton", Decimal(1), second_net, second_net, second_rate, second_vat, second_net + second_vat)
        expected["lines"].append(second)
        keys = ("description", "quantity", "unit_price", "ht", "vat_rate", "tva", "ttc")
        rows.extend(("Ligne 2 " + key, value) for key, value in zip(keys, second))
        net += second_net
        vat += second_vat
        expected.update(net=net, vat=vat, gross=net + vat)
    if index % 9 == 0:
        arabic_labels = {"Document": "نوع", "Facture": "رقم الفاتورة", "Date": "التاريخ", "Devise": "العملة",
                         "Fournisseur": "المورد", "Supplier fiscal ID": "المعرف الجبائي للمورد",
                         "Article": "سطر 1 الوصف", "Quantite": "سطر 1 الكمية", "Prix unitaire": "سطر 1 السعر",
                         "Ligne HT": "سطر 1 الصافي", "Ligne TVA": "سطر 1 الاداء", "Ligne TTC": "سطر 1 المجموع"}
        rows = [(arabic_labels.get(key, key), "شراء" if key == "Document" else value) for key, value in rows]
    labels = ["Total HT", "Total TVA", "Total TTC"] if index % 3 else [
        "المجموع دون الاداء", "الاداء على القيمة المضافة", "المجموع مع الاداء"]
    rows += list(zip(labels, [net, vat, net + vat]))
    rng.shuffle(rows)
    image = Image.new("RGB", (950, 100 + len(rows) * 62), "white")
    draw = ImageDraw.Draw(image)
    face = ImageFont.truetype(str(font), rng.randint(26, 36))
    for line, (label, value) in enumerate(rows):
        value = f"{value:.3f}" if isinstance(value, Decimal) else str(value)
        rtl = ord(label[0]) > 127
        if rtl and isinstance(value, str) and all(c in "0123456789." for c in value):
            value = value.translate(str.maketrans("0123456789.", "٠١٢٣٤٥٦٧٨٩٫"))
        draw.text((870 if rtl else 50, 44 + 62 * line), f"{label}: {value}", font=face,
                  direction="rtl" if rtl else "ltr", anchor="ra" if rtl else "la", fill="#333333")
    mode = index % 5
    if mode == 1:
        image = image.rotate(2, fillcolor="white")
    if mode == 2:
        image.thumbnail((600, 750))
    buf = BytesIO()
    image.save(buf, ["PNG", "PNG", "JPEG", "PDF", "JPEG"][mode])
    return buf.getvalue(), "pdf" if mode == 3 else "image", expected


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--font", required=True, type=Path)
    parser.add_argument("--split", choices=("development", "held-out"), default="held-out")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    rng = random.Random(8876 if args.split == "development" else 735819)
    count = 20 if args.split == "development" else 100
    correct, missing = Counter(), Counter()
    bilingual_correct = Counter()
    bilingual_count = 0
    rejected = 0
    elapsed = []
    for index in range(count):
        body, kind, expected = sample(index, rng, args.font)
        start = perf_counter()
        try:
            invoice, _ = ingest_document(body, kind, case_id="benchmark", client_id="synthetic",
                                         document_id=f"sample-{index}", expected_role="purchase")
            actual = dict(reference=invoice.reference, date=str(invoice.issued_on) if invoice.issued_on else None,
                          supplier=invoice.supplier.name if invoice.supplier else None,
                          fiscal=next((i.value for i in invoice.supplier.fiscal_ids), None) if invoice.supplier else None,
                          lines=[(line.description, line.quantity, line.unit_price, line.net, line.vat_rate, line.vat, line.gross) for line in invoice.lines], **{k: getattr(invoice.declared, k) for k in ("net","vat","gross")})
        except IntakeError:
            rejected += 1
            actual = {}
        elapsed.append(perf_counter()-start)
        bilingual_count += index % 3 == 0
        for field, value in expected.items():
            if index % 3 == 0:
                bilingual_correct[field] += actual.get(field) == value
            correct[field] += actual.get(field) == value
            missing[field] += actual.get(field) is None
    report = [f"# OCR · {args.split}", "", f"{count} documents synthétiques, {rejected} rejets.",
              "", "| Champ | Exact | Manquant | Incorrect |", "|---|---:|---:|---:|"]
    for k in expected:
        report.append(f"| {k} | {correct[k]} | {missing[k]} | {count-correct[k]-missing[k]} |")
    report += ["", f"Pièces avec totaux arabes ({bilingual_count}) · HT {bilingual_correct['net']}, "
               f"TVA {bilingual_correct['vat']}, TTC {bilingual_correct['gross']} exacts."]
    report += ["", f"Latence médiane {median(elapsed):.2f} s, P95 {quantiles(elapsed,n=20)[18]:.2f} s.",
               "", "Factures à une ou deux lignes et plusieurs taux. Le champ lines exige des lignes intégralement exactes. Totaux français ou arabes, JPEG, PNG et PDF rasterisés. "
               "Les graines de développement et de mesure sont distinctes. Les gabarits sont apparentés."]
    args.output.write_text("\n".join(report)+"\n", encoding="utf-8")


if __name__ == "__main__":
    main()
