# ComptaFlow architecture and acceptance

Audit date 2026-12-06, Africa/Tunis. Starting branch and main were at `c314b0a`. The prior `be389d5` tree supplies the encrypted database migration fixture. Verification uses synthetic data. API routes below are relative to `/api/cases/{case_id}` unless specified.

## Architecture

```mermaid
flowchart TD
  Intake[Browser intake and upload] --> Parse[Bounded local parsing and OCR]
  Parse --> Review[Accountant compares, corrects and approves exact revisions]
  Parse -. Uncertain sourced value .-> Candidate[Optional Ollama source candidate]
  Candidate --> Review
  Review --> Token[Local tokenization and encrypted revision map]
  Token --> Fraud[Authorized local identity checks and fraud dispositions]
  Fraud --> Privacy[Minimize and scan exact provider envelope]
  Privacy --> Approval[Human approval of digest, mode and destination]
  Approval --> Local[Loopback Ollama]
  Approval --> Cloud[Groq receives approved pseudonymous synthetic payload]
  Local --> Validate[Independent validation against deterministic accounting]
  Cloud --> Validate
  Validate --> Restore[Restore only selected fields from the matching local map]
  Restore --> Workbook[Build and preview provisional seven-sheet workbook]
  Workbook --> Release[Human report and exact digest release approvals]
  Release --> Download[Scoped Excel download]
```

## Traceability matrix

| Requirement | Implementation | API | Frontend | Automated test | Live or manual evidence | Status |
| --- | --- | --- | --- | --- | --- | --- |
| Request, plan, documents and clarification | `Agent`, `assess_intake`, `choose_action`, `Workflow.create_case/snapshot` | `POST /api/cases`, `/agent`, `GET /plan` | Local intake option, pause and resume, plan and trace | `test_agent`, `test_local_agent` | Live Qwen classified intake and selected separate JSON and scanned-PDF tools through Chromium. It requested missing documents and advanced the authorized case through review, analysis and export. | PASS |
| Executable coordinator and authorization | `Agent._build`, `choose_parser`, authorized `Workflow` methods | `/agent`, existing scoped actions | Agent status and normal human controls | `AgentTests.test_cross_client_and_model_approval_bypass_are_rejected`, concurrency and restart tests | The graph executes only stage-allowed operations. Several of the twenty capabilities are coupled inside one backend operation, including tokenization/screening and restoration/workbook generation. The registry still describes those as individual capabilities. | PARTIAL |
| Deterministic extraction and normalization | `Workflow.upload_document`, `document_formats.ingest_document`, `document_adapters.ingest_document`, `xml_ingestion.ingest_xml` | `POST /documents`, `GET /invoices/{id}`, `GET /invoices/{id}/page/{n}` | Upload, source comparison and page highlighting | `test_document_formats`, `test_document_adapters`, `test_xml_ingestion` | JSON, ComptaFlow XML, UBL/TEIF-style, CII, native PDF, scanned PDF, PNG and French JPEG reached browser review. Arabic totals, numeral normalization and multiple numbered lines passed tests using synthetic extracted rows. Arbitrary Arabic layouts are outside that evidence. | PASS |
| Local LLM assistance | `local_agent.propose`, `Workflow.suggest_correction` | `POST /invoices/{id}/suggest` | Reviewer-only source candidate button | `LocalAgentTests.test_candidate_requires_exact_visible_value_and_does_not_edit`, browser acceptance runner | A French JPEG upload produced a measured OCR confidence of 0.730 for total HT. Live Ollama proposed 200.000 TND with evidence, and the invoice remained at unverified revision 1. | PASS |
| Human correction and exact invoice approval | `Workflow.inspect_invoice/correct_invoice/approve_invoice/complete_verification` | Invoice detail, `/correct`, `/approve`, `POST /verify` | Side-by-side source and revision review | `WorkflowTests.test_restart_scope_encryption_and_approval_invalidation` | Chromium corrected a source reference and reapproved the changed revision before continuing. | PASS |
| Local mapping before identity-dependent fraud | `privacy.local_identity_map`, `Workflow.screen_fraud/complete_fraud_review`, `fraud_history.screen_history` | `/fraud`, `/fraud/disposition`, `/fraud/complete` | Fraud evidence and dispositions | `WorkflowTests.test_screening_loads_verified_history_from_the_same_client`, `test_fraud_history`, restoration ordering test | Local browser traversed the stage. Automated tests exercise findings, same-client history, and persisted exclusions. | PASS |
| Final minimization and explicit provider approval | `Workflow.prepare_privacy/approve_privacy/prepare_analysis/approve_analysis`, `model_dispatch.make_request`, `privacy._scan` | `/privacy`, `/privacy/approve`, `/analysis`, `/analysis/approve` | Projection, destination and digest previews | `test_privacy`, `test_provider_request`, `test_model_modes_reservation_retry_and_digest_bound_workbook` | Browser reviewed both the projection and the exact local request. Cloud byte equality and forbidden sends were verified under simulated transport. | PASS |
| Execute real local model | `Workflow.run_analysis`, `model_dispatch.send` | `POST /analysis/run` | Send approved request | `test_model_modes_reservation_retry_and_digest_bound_workbook` | Live loopback Ollama completed the browser case and passed result validation. | PASS |
| Execute real cloud model | Same dispatch, pinned Groq `openai/gpt-oss-20b` | `POST /analysis/run` | Cloud mode with fresh human approval | `test_model_modes_reservation_retry_and_digest_bound_workbook` | Approved synthetic probe with supplied credential returned HTTP 403. A successful end-to-end Groq run remains unverified. | BLOCKED |
| Independent result and accounting validation | `analysis_validation.validate_result`, `accounting.compute_totals/post_invoice`, `reports.build_workbook` | `POST /analysis/run`, `POST /workbook` | Analysis status, workbook preview | `test_analysis_validation`, `test_contracts`, `test_invoice_smoke` | Browser downloaded a workbook after live local validation. Financial statements remain provisional. | PASS |
| Individually authorized restoration | `Workflow.approve_analysis/prepare_workbook`, `privacy.identity_fields` | `POST /analysis/approve`, `POST /workbook` | Separate choices for reference, supplier/customer names and fiscal IDs | `test_restoration_is_individually_authorized_and_local` | Browser restored the selected reference. Tests verified that selecting a supplier name leaves reference, customer name and fiscal IDs out, and that bank restoration is rejected. | PASS |
| Exact workbook approval, release and download | `Workflow.approve_workbook/release_workbook/download_workbook` | `/workbook/approve`, `/workbook/release`, `/workbook/download` | Preview, approve, release and download | `test_model_modes_reservation_retry_and_digest_bound_workbook`, `test_modified_encrypted_workbook_is_rejected_after_release` | Chromium downloaded the approved workbook after both gates. | PASS |
| Versioned storage and checkpoints | `Workflow.__init__/prepare_privacy`, `EncryptedCheckpoint`, `Agent.advance` | `/agent`, existing workflow routes | Restored coordinator status | `test_migration`, `test_agent` | A database generated with actual `be389d5` code migrated to schema version 2 with encrypted document bytes unchanged. Recovery reconstructed the revision-bound map. Checkpoint restart and concurrent run exclusion passed automated tests. | PASS |
| Linux lifecycle and CI | `scripts/*-local.sh`, `scripts/test-linux-lifecycle.sh`, `document-validation.yml` | `GET /health` | Loopback workspace | Bash syntax, Linux process smoke, workflow suite, live OCR checks | The Linux smoke covers duplicate start, health, and shutdown with a simulated Ollama readiness endpoint. WSL access was denied on the Windows host, and a full Linux setup with real Ollama remains unverified. | PARTIAL |

## Negative acceptance and regression

| Condition | Observed outcome |
| --- | --- |
| Missing roles, malformed documents, unsafe XML | Checklist required missing roles. Malformed and oversized inputs and XML containing a DTD were rejected by ingestion tests. |
| Incorrect totals and duplicates | Rules flagged them. An unresolved blocking discrepancy prevented progression and excluded amounts stayed out of the final projection. |
| Abnormal amounts, supplier behavior, bank changes | Synthetic history tests raised the relevant findings with scoped evidence and checked insufficient history. |
| Cross-client access, stale approvals, audit write failure | Access and version checks rejected unsafe operations. A failed audit write rolled back the state change. |
| Privacy collision, premature dispatch, invalid analysis | Tests rejected canary collisions, unapproved dispatch, foreign evidence and fabricated balanced postings. |
| Timeout, restart and retry | Tests covered uncertainty after transport failure and recovery of an interrupted committed reservation. No automatic resend occurred. |
| Unauthorized identity fields | A client could not approve restoration, and a reviewer could not select bank IDs. |
| Formula-like cell content and workbook tampering | Workbook tests preserved formula-like content as text and rejected modified ciphertext after approval and release. |
| Encrypted restart persistence | Reopened cases retained correction history and valid approvals. Tests checked that selected raw values and session tokens were absent from database bytes. |

**Acceptance**: Both local regression commands passed all 77 tests with Poppler and Tesseract installed. The Chromium coordinator rehearsal used a scanned purchase PDF, a sales JSON invoice, real Ollama and simulated reviewer clicks. It reached the approved seven-sheet download after the invoice, privacy, provider, restoration, report and release gates. A second rehearsal uploaded and inspected all eight fixture variants. The browser runner also verified local assistance on a naturally uncertain synthetic JPEG field. Groq remained blocked by HTTP 403.

**Remaining architecture work**: The bounded graph exposes stage-specific actions. Some contract entries remain grouped behind a single backend command. Source candidates are limited to evidence-backed visible values. The web path uses one ingestion entry point and currently retains a separate legacy raster helper for older callers. The bundled privacy implementation is structured local minimization, separate from the standalone GLiNER service described in the earlier API guide.

## Agent, tools and approvals

```mermaid
flowchart LR
  Read[Read authorized case] --> Choose[Ollama selects typed action]
  Choose --> Check[Recheck case version and allowed action]
  Check --> Act[Execute existing scoped command]
  Act --> Observe[Observe and audit result]
  Observe --> Read
  Act --> Wait[Persist approval interrupt]
  Wait --> Resume[Reviewer records decision and resumes]
  Resume --> Read
```

## Extraction and trust boundary

```mermaid
flowchart LR
  File[Original file] --> Route[Verify signature and select parser]
  Route --> Native[JSON XML or PDF text extraction]
  Route --> OCR[Local raster OCR]
  Native --> Evidence[Typed invoice and source anchors]
  OCR --> Evidence
  Evidence --> Candidate[Optional local evidence candidate]
  Candidate --> Human[Human accepts or corrects exact revision]
  Evidence --> Human
```

```mermaid
flowchart LR
  Map[Encrypted local mapping] --> Fraud[Local fraud decisions]
  Fraud --> Envelope[Minimized case envelope]
  Envelope --> Approval[Exact digest and destination approval]
  Approval --> Ollama[Loopback Ollama]
  Approval --> Groq[Explicit reviewer send to Groq]
  Ollama --> Validate[Independent validation]
  Groq --> Validate
  Map --> Restore[Restore selected fields locally]
  Validate --> Restore
  Restore --> Export[Seven-sheet provisional workbook]
  Export --> Release[Review and exact workbook release]
```
