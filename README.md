# ComptaFlow AI

A local-first invoice analysis workflow for INSIGHT 2.0.

## XML invoice profiles

XML intake is limited to 1 MiB, rejects DTDs and entities, bounds element count
and nesting, and normalizes two profiles into the same invoice record:

- UBL 2.1, including TEIF-style Tunisian e-invoices (`Invoice-2` namespace)
- UN/CEFACT Cross Industry Invoice (`CrossIndustryInvoice:100` namespace)

The upload slot supplies the purchase or sale direction because XML profiles do
not carry a consistent direction element. Install the parser dependency with
`python -m pip install -r requirements-ingestion.txt` and run
`python -m unittest discover -s tests` from the repository root.
