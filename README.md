# ComptaFlow AI

ComptaFlow is a local-first accounting assistant for the expert-comptable.
Managed companies and their accounting dossiers live in the expert's workspace.
**L’IA prépare. Le code vérifie. L’expert-comptable décide.**

## Run the workspace

Use Python 3.12, Ollama 0.40.21 with `qwen2.5:7b`, Poppler (`pdfinfo`,
`pdftotext`, `pdftocairo`), and Tesseract with `eng`, `fra`, and `ara`.
Keep Ollama on `127.0.0.1:11434` and the workspace on `127.0.0.1:8765`.

### Linux

On Ubuntu 24.04, start Ollama and run:

```bash
bash scripts/setup-local.sh
export COMPTAFLOW_STORAGE_KEY="$(cat data/storage.key)"
.venv/bin/python -m app.web provision cabinet-demo expert-demo
unset COMPTAFLOW_STORAGE_KEY
bash scripts/start-local.sh
bash scripts/check-local.sh
bash scripts/stop-local.sh
```

### Windows

Install Ollama, Poppler, and Tesseract with all three language packs. Add
Poppler and Tesseract to PATH for the shell that starts the app. If using
portable builds, set `TESSDATA_PREFIX` to the folder containing the trained
data. Start Ollama and pull `qwen2.5:7b`.

```powershell
.\scripts\local.ps1 setup
$env:COMPTAFLOW_STORAGE_KEY = (Get-Content data/storage.key -Raw).Trim()
& .\.venv\Scripts\python.exe -m app.web provision cabinet-demo expert-demo
Remove-Item Env:COMPTAFLOW_STORAGE_KEY
.\scripts\local.ps1 start
.\scripts\local.ps1 check
.\scripts\local.ps1 stop
```

The PowerShell commands accept `-Port` for an alternate loopback port.
Set `COMPTAFLOW_VENV_PYTHON` to an existing virtual environment's Python
to reuse it. The application setup preserves the storage key. When importing
an existing SQLite file, supply its original `COMPTAFLOW_STORAGE_KEY` before
first setup. Keep a private backup of the key separately from the database.

Open the workspace with the expert token printed by local provisioning.
Create a company, select a reporting period, and enter an instruction.
Upload one or more JSON/XML/PDF/PNG/JPEG files per batch and review the
per-file results. Use `fixtures/purchase-invoice.json` and
`fixtures/sale-invoice.json` for a short accounting example.
Generate synthetic scanned and image fixtures with
`python -m scripts.render_invoice_fixtures data/fixtures`.

`/health` checks liveness. `/health/readiness` checks SQLite, OCR tools and
languages, the installed Ollama model digest, and agent readiness, returning
503 when a required component fails. The optional cloud status reflects
credential configuration. Successful inference requires a separate probe.

### Upgrade an existing database

Back up the SQLite database, any SQLite WAL and checkpoint files, and the
storage key. Setup brings the database to schema v4. It preserves the expert credentials and company assignments introduced in v3 and adds encrypted document metadata. Legacy tokens cannot authenticate. A trusted operator
provisions a new expert, creates the intended company in the UI, then runs
`python -m app.web adopt-legacy WORKSPACE EXPERT COMPANY_ID CASE_ID` with the
same storage key. Assignment verifies the encrypted request and preserves the
historic encryption scope for all dossier records.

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
only after review. The expert can authorize individual identity fields for local restoration. The workbook marks statements provisional because opening balances
and supporting ledgers are outside the demo.

## Run tests

```powershell
python -m unittest discover -s tests
```

Set `COMPTAFLOW_REQUIRE_LIVE_OCR=1` with Poppler and English Tesseract data
available for mandatory OCR integration tests. The Linux CI job installs French
and Arabic data as well and checks all three packs.

To rehearse the synthetic browser flow, install `playwright-core@1.65.2`
with Node.js 20 or newer and make the installation available on `NODE_PATH`. Run
`python -m scripts.run_browser_acceptance --browser /path/to/chromium` with
Ollama, Poppler and Tesseract available. Node is needed only for browser acceptance. The script uses an isolated
case, simulated expert clicks and a verified seven-sheet workbook under
`data/browser-acceptance`. Add `--screenshots docs/screenshots` to capture the
synthetic screens. Add `--accessibility` with `axe-core@4.10.3` installed on
`NODE_PATH` to check the key desktop and mobile screens.

See the [interface and demonstration guide](docs/WORKSPACE_UI.md) and the
[OCR benchmark](docs/OCR_BENCHMARK.md).

## Local coordinator

Assisted intake and parser routing are enabled by default. Ollama selects
the intent and an eligible extraction tool, and the server checks the tool
against the detected file signature. Document evidence stays local. A model
suggestion remains a proposed value until the expert corrects and verifies
the invoice.

| Instruction | Completion |
| --- | --- |
| Verify an invoice | Exact revision verification. One invoice direction suffices. |
| Investigate duplicates or RIB changes | Fraud findings and expert dispositions using company history. |
| Prepare an accounting report | Verification, fraud, privacy, approved inference, independent validation and exact Excel release. |

The bounded LangGraph coordinator resumes after uploads and expert decisions.
Its checkpoints are encrypted and its operations are recorded with the
dossier. The expert can suspend automatic resumption or use deterministic
intake as a fallback. Ollama failure is reported locally. Groq uses an
explicit provider choice, exact request approval and separate send action.
Bank information and raw sources stay local. The expert can authorize
restoration of individual identity fields after validated analysis.

## Demo runtime

Use Python 3.12 from the repository root. The reference interpreter is 3.12.10. The probe uses the Python standard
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

## Reference history (optional)

Import a fictitious, accountant-approved reference JSON in the document workspace before HV1 completion. The file is stored encrypted for that mission, never sent to the model. The supported explicit schema is:

```json
{"schema":"comptaflow-reference-v1","records":[
  {"reference":"HIST-001","issued_on":"2026-01-01","direction":"purchase","gross":"119.000",
   "supplier":{"name":"Synthetic Paper Supplier","fiscal_id":"SYNTHETIC-ID","bank_account":"SYNTHETIC-RIB"}}
],"policy":{"review_threshold":"10000","threshold_margin_pct":"5","approved_suppliers":["Synthetic Paper Supplier"],"related_parties":["Synthetic Related Customer"]}}
```

These values are examples, not Tunisia-wide legal thresholds. Omit policy fields when no verified reference exists. Only provide an approved-supplier register when it is intended to be complete. Other schemas are rejected rather than guessed. The original official `historique_reference.json` must be mapped to this contract after inspecting its actual structure. The engine does not infer a fictitious sale from a related party or invoice alone.

### Adaptive confidentiality policy (HV2)

Ollama local analysis defaults to pseudonymized, minimal data. An expert may explicitly disable pseudonymization for the pinned local model `qwen2.5:7b`. The exact request then adds only invoice references and supplier/customer names for included invoices; original documents, bank accounts, fiscal IDs and addresses are not sent as dedicated fields. Internal evidence/accounting tokens and encrypted local mappings are retained for validation and export. The local transport uses the fixed loopback endpoint, no proxy and no redirects. This assumes the operator runs the trusted local model without remote forwarding or telemetry.

Groq always requires pseudonymization. The server rejects a cloud request with direct identity context, verifies its permitted envelope and requires exact digest-bound approval before dispatch. The same independent accounting validation and final workbook approval apply to both routes. A retry requires a fresh request and fresh approval.
