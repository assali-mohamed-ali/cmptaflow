# ComptaFlow AI

A local-first invoice analysis workflow for INSIGHT 2.0.

## XML invoice profiles

XML intake is limited to 1 MiB, rejects DTDs and entities, bounds element count
and nesting, and normalizes two profiles into the same invoice record:

- UBL 2.1, including TEIF-style Tunisian e-invoices (`Invoice-2` namespace)
- UN/CEFACT Cross Industry Invoice (`CrossIndustryInvoice:100` namespace)

The upload slot supplies the purchase or sale direction for UBL and CII.
The ComptaFlow XML v1 profile carries its own direction. All three profiles
are supported through `app.document_adapters.ingest_document`.

## Local development

Create a virtual environment with `python -m venv .venv`, then use its Python
to install `requirements.txt` and run the suite:

```powershell
.venv/Scripts/python.exe -m pip install -r requirements.txt
.venv/Scripts/python.exe -m unittest discover -s tests
```

Put Poppler (`pdfinfo`, `pdftotext`, `pdftocairo`) and Tesseract with the
English language data on PATH for real PDF and OCR tests. Set
`COMPTAFLOW_REQUIRE_LIVE_OCR=1` to require the live OCR test.
