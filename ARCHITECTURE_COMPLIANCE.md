# ComptaFlow architecture and acceptance

The expert-comptable is the sole interactive business actor. A company is a managed accounting entity. An expert belongs to a workspace and may open only dossiers linked to companies for which that expert holds access. The agent runs in that authorized context and has a restricted tool set. The initial branch head was `2831ba7` on PR #29 and the main baseline was `c314b0a`.

## Architecture

```mermaid
flowchart TD
    Expert[Expert-comptable] --> Workspace[Authorized workspace and companies]
    Workspace --> Dossier[Company dossier and expert instruction]
    Dossier --> Intake[Ollama classifies the deliverable]
    Dossier --> Route[Ollama routes verified file signatures]
    Route --> Parser[Deterministic local extraction and normalization]
    Intake --> Graph[Bounded LangGraph with encrypted checkpoints]
    Parser --> Graph
    Graph --> Review[Expert verifies exact invoice revisions]
    Review --> Intent{Approved scope of work}
    Intent -->|Invoice review| Verified[Verified invoices]
    Intent -->|Fraud or full report| Fraud[Local tokenization and company-scoped fraud checks]
    Fraud --> Decisions[Expert records dispositions]
    Decisions -->|Fraud review| Findings[Reviewed findings]
    Decisions -->|Full report| Minimize[Deterministic minimization and exact payload scan]
    Minimize --> Approve[Expert approves digest, destination and restoration choices]
    Approve --> Ollama[Local Ollama]
    Approve --> Send[Separate expert send for optional Groq]
    Ollama --> Validate[Independent Decimal accounting validation]
    Send --> Validate
    Validate --> Restore[Restore approved fields locally]
    Restore --> Workbook[Provisional seven-sheet workbook]
    Workbook --> Release[Expert approves and releases exact bytes]
    Release --> Download[Authorized Excel download]
```

The graph observes the current version, requests a structured Ollama action when several actions qualify, validates it, then runs a bounded business command or pauses. Single permitted transitions are deterministic. The expert writes revision approvals, fraud dispositions, privacy approvals, model and restoration approval, explicit cloud dispatch, workbook approval and release. The graph records operations and their versions without storing internal model reasoning.

Schema v3 adds workspace, expert session, company access and dossier routing tables. Each workflow operation starts with expert authentication and checks the authorized dossier before decrypting it. New dossiers bind their company ID into encryption. Migration preserves the old internal scope for historical ciphertext, hashes, pseudonyms and checkpoints. Old tokens cannot authenticate. A trusted local operator explicitly assigns each legacy dossier after authenticating its encrypted request. Fraud history uses the dossier’s assigned company independently of its historic encryption scope.

## Executable tools

| Capability | Execution and authority |
| --- | --- |
| Plan intake, parse JSON, parse XML, extract PDF, extract image | Ollama chooses the intent and proposes the parser. `assess_intake`, `choose_parser` and `Workflow.upload_document` bind those decisions to the request and real signature. |
| Normalize invoice, inspect missing fields | Typed deterministic adapters and `local_agent.plan` prepare invoice values, evidence and clarification. |
| Request human verification | The agent interrupts at `invoice_verification`. The expert approves the exact revision via the scoped API. |
| Pseudonymize, screen fraud | `Workflow.screen_fraud` creates the encrypted local map and compares only company history. The expert records dispositions. |
| Scan privacy, prepare analysis, request approval | `Workflow.prepare_privacy` and `prepare_analysis` minimize and check exact bytes. The graph pauses for digest, destination and restoration approval. |
| Dispatch local and cloud analysis | Local dispatch can run after expert approval. Cloud requires the separate expert send even after approval. The gateway binds dispatch to exact bytes and an approved destination. |
| Validate analysis, restore fields, generate workbook | Deterministic accounting validates the reply. Workbook preparation restores only the approved fields and builds the seven sheets. |
| Request report approval, release workbook | The agent pauses for both expert decisions. Release and download share the approved digest and company authorization. |

## Traceability matrix

Dossier API paths below are relative to `/api/cases/{id}`.

| Requirement | Implementation | API | Frontend | Test | Live evidence | Status |
| --- | --- | --- | --- | --- | --- | --- |
| A · Full accounting report | `Agent`, `Workflow`, Decimal accounting, `reports` | `/agent`, `/analysis`, `/workbook` | Report review, release and download | Workbook integrity, report oracle and browser runner | Windows and Ubuntu Chromium imported scanned and native PDFs plus JSON, rejected one malformed file without discarding the others, excluded a verified duplicate and reached the approved download using live Ollama. | PASS |
| B · Invoice verification | Intent-specific plan and one-direction verification | `/documents`, `/invoices/{id}/approve`, `/agent` | Source evidence and candidate | `test_agent`, `test_local_agent`, browser runner | French JPEG produced an evidence-linked 200.000 TND candidate and reached verification. | PASS |
| C · Fraud-only work | Company-scoped history, findings and dispositions | `/fraud`, `/fraud/disposition` | Fraud panel and evidence | `test_fraud_history`, `test_workflow`, browser runner | Chromium on both platforms found a duplicate and a change of RIB using synthetic company history. The fraud-only workflow completed after both expert decisions. | PASS |
| D · Missing information and batch intake | Bounded intake plan, safe format routing, per-file outcomes | `POST /documents`, `/agent` | Clarification, batch upload and auto-resume | `test_agent`, real OCR and browser runner | Browser resumed after missing documents were uploaded. | PASS |
| E · Expert and company isolation | Workspace, grants, dossier-scope joins and authenticated storage | `/api/companies`, all dossier routes | Managed company and dossier chooser | `test_migration`, `test_workflow` | A database created by the actual `2831ba7` code migrated with its original ciphertext and audit actor unchanged. A second expert received HTTP 403 for the dossier and workbook; eight variants reached review for the authorized expert. | PASS |
| F · Recovery and single dispatch | Encrypted checkpoints, execution lock, dispatch reservation | `/agent`, `/analysis/recover` | Pending decisions and recovery control | `test_agent`, dispatch recovery and tamper tests | Restarted the Windows application at the invoice verification gate. The same run resumed to privacy approval with one fraud write. A simulated interrupted cloud transport was never resent. | PASS |
| G · Groq live acceptance | Exact-byte cloud gateway with privacy scan and explicit send | `/analysis/approve`, `/analysis/run` | Explicit cloud send | Simulated exact-byte transport, stale approval and retry tests | Both the model listing and the approved synthetic structured chat request for `openai/gpt-oss-20b` returned HTTP 403 and a plain-text response. No successful Groq response could be validated. | BLOCKED |
| Linux operation | Native Bash scripts, Linux process identity, readiness probes | `/health`, `/health/readiness` | Loopback workspace | Ubuntu 24.04, real OCR and simulated model readiness | Ubuntu 24.04 ran all 81 tests with real OCR. Bash setup preserved the existing key and passed start, readiness and stop. The full Chromium workflow passed against native Linux Ollama 0.40.21 with Qwen2.5 7B on the RTX 5050 GPU. | PASS |
| Windows operation | PowerShell lifecycle and ACL-protected key | `/health`, `/health/readiness` | Loopback workspace | Windows regression, live OCR and browser runner | Windows ran all 81 tests with real OCR. Setup, start, readiness, stop and restart passed on the local host, and Windows Chromium completed the live Ollama rehearsal. | PASS |
| Individual identity restoration | Encrypted maps, consent bound to provider request and workbook | `/analysis/approve`, `/workbook` | Five separate checkboxes | Each field on its own, all fields together, and forbidden fields | Browser restored a selected reference after real validated local inference. | PASS |

Automated browser clicks represent synthetic expert decisions. The workbook uses the configured demo chart and marks the financial statements provisional. Its oracle requires TND purchase HT/TVA/TTC of 100/19/119, sales of 200/38/238, 357 in both debit and credit, 100 invoice-based profit and 19 net VAT. The seven sheet identifiers are stable. Formula-like content is written as text.

The privacy boundary keeps originals, direct identities, bank data, source excerpts and encryption material local. The cloud envelope contains minimized pseudonymous accounting data. Structured local privacy and exact byte scanning run in the workspace. The standalone anonymization service from the earlier API guide has no role in this execution path.

Linux CI tests a simulated Ollama readiness endpoint separately from live native inference. The complete local suites passed 81 tests per platform with real OCR. The standalone Windows CI regression runs without requiring OCR dependencies.

The regression suite covers unauthorized tools, actor spoofing, injected document text, invalid actions, stale invoice and model approvals, privacy bypass, out-of-scope downloads and restoration, tampered workbooks, concurrent runs and bounded execution.
