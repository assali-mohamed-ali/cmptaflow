# ComptaFlow AI

A local-first invoice analysis workflow for INSIGHT 2.0.

## Run the local workspace

### Linux setup

On a Debian or Ubuntu system with Python 3.12, run `bash scripts/setup-local.sh`.
It installs the Python and OCR dependencies and preserves the existing storage key.
Install and start Ollama using its official Linux instructions if it is absent.
Use `bash scripts/start-local.sh`, `bash scripts/check-local.sh` and
`bash scripts/stop-local.sh` to operate the loopback-only workspace. The stop
script checks the process identity and leaves Ollama running. Keep
`data/storage.key` private and back it up separately from the encrypted database.
For an existing database, supply its current key as `COMPTAFLOW_STORAGE_KEY`
before the first setup.

### Windows setup

Run from the repository root using Python 3.12.10. Set `COMPTAFLOW_STORAGE_KEY`
to a base64-encoded 32-byte key. Keep the same key when restarting against the
same database and store it separately from the repository. For a new synthetic
database you can initialize the current PowerShell session with
`$env:COMPTAFLOW_STORAGE_KEY = python -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"`.

```powershell
python -m pip install -r requirements.txt
python -m app.web provision demo client client
python -m app.web provision demo accountant reviewer
python -m app.web serve
```

Open [the local workspace](http://127.0.0.1:8765) and use a provisioned session
token. The client can create a synthetic case and attach purchase and sales JSON
invoices. Use `fixtures/purchase-invoice.json` and `fixtures/sale-invoice.json`
for the shortest path. The reviewer can compare original sources and revisions, correct
fields, approve exact revisions, screen and disposition fraud findings, and
review the protected projection, and approve the exact model request. After
validation, the reviewer can preview and release a seven-sheet workbook.
Case changes and audit events share a
database transaction. The demo database defaults to `data/demo.sqlite3`.

The adapter also accepts native PDFs, scanned PDFs, PNG/JPEG images, the
ComptaFlow XML format, and a restricted UBL 2.1 demo profile. Run
`python -m scripts.render_invoice_fixtures data/fixtures` for the synthetic PDF
and image examples. The two XML examples are in `fixtures/`. The image adapters
read the demonstrated English and French labeled layouts. Reviewers can select
a source field to highlight its position on the original page.
Put Poppler (`pdfinfo`, `pdftotext`, `pdftocairo`) and Tesseract with the
required language data on PATH for real PDF and OCR tests.

## XML invoice profiles

XML intake is limited to 1 MiB, rejects DTDs and entities, bounds element count
and nesting, and normalizes the supported profiles into the same invoice record:

- UBL 2.1, including TEIF-style Tunisian e-invoices (`Invoice-2` namespace)
- UN/CEFACT Cross Industry Invoice (`CrossIndustryInvoice:100` namespace)
- ComptaFlow XML v1, which carries its own direction

The upload slot supplies the purchase or sale direction for UBL and CII. All
three profiles are supported through `app.document_adapters.ingest_document`
and the demo workspace.

The local model runs through Ollama. The approved cloud envelope contains
minimized pseudonymous invoice fields and accounting facts and goes to Groq
only after review. The reviewer can authorize invoice reference restoration on
the laptop. The workbook marks statements provisional because opening balances
and supporting ledgers are outside the demo.

## Run tests

```powershell
python -m unittest discover -s tests
```

Set `COMPTAFLOW_REQUIRE_LIVE_OCR=1` with Poppler and English Tesseract data
available for mandatory OCR integration tests. The Linux CI job installs French
and Arabic data as well and checks all three packs.

To rehearse the synthetic browser flow, install `playwright-core@1.65.2`
with Node.js and make the installation available on `NODE_PATH`. Run
`python -m scripts.run_browser_acceptance --browser /path/to/chromium` with
Ollama and Tesseract running or installed locally. The script uses an isolated
case, simulated reviewer clicks and a verified seven-sheet workbook under
`data/browser-acceptance`.

## Local coordinator

Select **Interpret the request with local Ollama** for model-assisted intake.
On upload, **Let Ollama select the extraction tool** sends the detected file
format to the local model. The backend compares the selected action with the
signature before parsing. Supported XML includes ComptaFlow, UBL/TEIF-style and
CII. Visual invoice layouts support labeled French and Arabic totals, decimal
commas and numbered lines. Review each source before approving it.

A reviewer can select a provider and click **Run or resume coordinator**. It
chooses permitted actions through a bounded LangGraph loop and persists the
checkpoint locally with authenticated encryption. The browser lists pending
decisions and tool outcomes. Approve each required artifact through its normal
review control and then resume. Local dispatch may run after exact approval.
Cloud dispatch still requires the separate **Send approved request** action and
a project key. The provider gateway sends the frozen bytes after checking the
recorded approvals, destination and privacy scan.

The tool registry is visible at the case plan endpoint. The model can select
only actions allowed at the current stage. Invoice, privacy, model, restoration
and workbook approvals are reviewer actions. A source candidate is a proposal
linked to evidence and has no effect until the reviewer saves and verifies it.
Run the coordinator locally with synthetic inputs. Cloud access and remaining
acceptance limits are recorded in [the compliance report](ARCHITECTURE_COMPLIANCE.md).

Set `COMPTAFLOW_REQUIRE_LIVE_OCR=1` to require the live OCR test.

## Demo runtime

Use Python 3.12.10 from the repository root. The probe uses the Python standard
library. Runtime pins are in `config/demo.toml`.

| Check | Setup | Run |
| --- | --- | --- |
| Local model | Start Ollama 0.40.21 and install `qwen2.5:7b` with `ollama pull qwen2.5:7b`. The probe checks the full installed digest. | `python -m scripts.probe_demo local` |
| OCR | Install Tesseract 5.5.3 with the French (`fra`) and Arabic (`ara`) trained data. Put the executable on PATH or set `TESSERACT_CMD` to its full path. | `python -m scripts.probe_demo ocr` |
| Cloud model | Review the synthetic JSON with `python -m scripts.probe_demo cloud-preview`. After approval, set the project key in `GROQ_API_KEY`. The probe sends one request using `openai/gpt-oss-20b`. | `python -m scripts.probe_demo cloud` |

The model probes require a complete JSON response that matches the expected
synthetic result. The local probe also checks the pinned chart policy against
the existing ledger oracle. The OCR probe checks the engine version and initializes
each language pack on a synthetic image. Each probe exits nonzero when a check
fails.

See the [Ollama structured output guide](https://docs.ollama.com/capabilities/structured-outputs),
[Tesseract installation guide](https://tesseract-ocr.github.io/tessdoc/Installation),
the [tessdata_fast 4.1.0 language files used in verification](https://github.com/tesseract-ocr/tessdata_fast/tree/4.1.0),
and [Groq structured outputs](https://console.groq.com/docs/structured-outputs).

## Demo policy

- Use synthetic documents and identities for the demo. Keep originals, direct
  identifiers, identity mappings, and secrets on the laptop.
- Prefer local processing. For workflow cloud analysis, require a privacy
  check and an accountant's approval of the exact minimized payload before
  sending it. The T01 cloud probe accepts no document or case inputs and sends
  only its built-in synthetic example when explicitly invoked. The preview
  prints the request body locally and needs no credential.
- Stop on failed checks, provider errors, or timeouts. Keep credentials in
  environment variables and exclude response bodies and credentials from logs.
- Use the repository's `demo-tnd-v1` accounting policy and ledger oracle for
  the demo. Use an accountant-reviewed chart mapping before making NC 01
  compliance claims or applying the policy to real books.
