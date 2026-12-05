"""Generate native, scanned and image variants of two synthetic invoice layouts."""

import argparse
from pathlib import Path

import pymupdf


PURCHASE = (
    "Role: purchase", "Reference: DEMO-DOC-001", "Date: 2026-12-01", "Currency: TND",
    "Supplier: Synthetic Paper Supplier", "Customer: Synthetic Demo Client",
    "Description: Synthetic stationery", "Quantity: 1", "Unit price: 100.000", "Discount: 0.000",
    "Line net: 100.000", "VAT rate: 19", "Line VAT: 19.000", "Line gross: 119.000",
    "Total net: 100.000", "Total VAT: 19.000", "Total gross: 119.000",
)
SALE = (
    "Facture: DEMO-DOC-002", "Devise: TND", "Document: vente", "Emission: 2026-12-02",
    "Client: Synthetic Stationery Customer", "Fournisseur: Synthetic Demo Client",
    "Total TTC: 238,000", "Total HT: 200,000", "Total TVA: 38,000",
    "Article: Synthetic stationery", "Prix unitaire: 200,000", "Quantite: 1",
    "Ligne HT: 200,000", "Taux TVA: 19", "Ligne TVA: 38,000", "Ligne TTC: 238,000",
)


def generate(directory):
    directory.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as purchase, pymupdf.open() as sale, pymupdf.open() as scan:
        for book, title, rows, inset in (
            (purchase, "SYNTHETIC PURCHASE INVOICE", PURCHASE, 46),
            (sale, "FACTURE DE DEMONSTRATION", SALE, 84),
        ):
            page = book.new_page(width=595, height=842)
            page.insert_text((inset, 66), title, fontsize=21, fontname="hebo")
            for index, row in enumerate(rows):
                page.insert_text((inset, 110 + 30 * index), row, fontsize=18)
        purchase.save(directory / "native-purchase.pdf")
        picture = purchase[0].get_pixmap(dpi=150, alpha=False)
        scan.new_page(width=595, height=842).insert_image(purchase[0].rect, pixmap=picture)
        scan.save(directory / "scan-purchase.pdf", deflate=True)
        picture.save(directory / "image-purchase.png")
        sale[0].get_pixmap(dpi=150, alpha=False).save(directory / "image-sale.jpg")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    generate(parser.parse_args().directory)


if __name__ == "__main__":
    main()
