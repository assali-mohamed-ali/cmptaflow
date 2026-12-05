# ComptaFlow architecture and acceptance

Audit date 2026-12-06, Africa/Tunis. Baseline GitHub main `be389d5`. Changes and verification use the local `architecture/local-acceptance` branch and synthetic fixtures. API routes below are relative to `/api/cases/{case_id}` unless specified.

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
| Request, plan, documents and clarification | `local_agent.plan/TOOLS`, `ingestion.plan_intake`, `Workflow.create_case/snapshot` | `POST /api/cases`, `GET /`, `GET /plan` | Case form, missing roles, clarification | `LocalAgentTests.test_plan_requests_missing_role_and_uses_local_default`, `WorkflowTests.test_browser_api_upload_and_reviewer_route` | Chromium created a case and attached missing roles. Model-independent coordinator exposes a read-only contract registry. Autonomous multi-tool planning remains unverified and the browser keeps human-driven stage navigation. | PARTIAL |
| Deterministic extraction and normalization | `Workflow.upload_document`, `document_formats.extract/decode`, `document_adapters.ingest_document`, `xml_ingestion.ingest_xml` | `POST /documents`, `GET /invoices/{id}`, `GET /invoices/{id}/page/{n}` | Upload control, source comparison, page highlighting | `test_document_formats`, `test_document_adapters`, `test_xml_ingestion` | Browser uploads reached review for JSON, ComptaFlow XML, UBL/TEIF-style fixture, CII, native PDF, scanned PDF, PNG, and French JPEG. Visual sources opened as PNG previews. | PASS |
| Local LLM assistance | `local_agent.propose`, `Workflow.suggest_correction` | `POST /invoices/{id}/suggest` | Reviewer-only source candidate button | `LocalAgentTests.test_candidate_requires_exact_visible_value_and_does_not_edit` | Live Ollama returned the exact value and evidence for a seeded uncertain synthetic field. The end-to-end browser candidate test on a naturally ambiguous uploaded scan remains unverified. | PARTIAL |
| Human correction and exact invoice approval | `Workflow.inspect_invoice/correct_invoice/approve_invoice/complete_verification` | Invoice detail, `/correct`, `/approve`, `POST /verify` | Side-by-side source and revision review | `WorkflowTests.test_restart_scope_encryption_and_approval_invalidation` | Chromium corrected a source reference and reapproved the changed revision before continuing. | PASS |
| Local mapping before identity-dependent fraud | `privacy.local_identity_map`, `Workflow.screen_fraud/complete_fraud_review`, `fraud_history.screen_history` | `/fraud`, `/fraud/disposition`, `/fraud/complete` | Fraud evidence and dispositions | `WorkflowTests.test_screening_loads_verified_history_from_the_same_client`, `test_fraud_history`, restoration ordering test | Local browser traversed the stage. Automated tests exercise findings, same-client history, and persisted exclusions. | PASS |
| Final minimization and explicit provider approval | `Workflow.prepare_privacy/approve_privacy/prepare_analysis/approve_analysis`, `model_dispatch.make_request`, `privacy._scan` | `/privacy`, `/privacy/approve`, `/analysis`, `/analysis/approve` | Projection, destination and digest previews | `test_privacy`, `test_provider_request`, `test_model_modes_reservation_retry_and_digest_bound_workbook` | Browser reviewed both the projection and the exact local request. Cloud byte equality and forbidden sends were verified under simulated transport. | PASS |
| Execute real local model | `Workflow.run_analysis`, `model_dispatch.send` | `POST /analysis/run` | Send approved request | `test_model_modes_reservation_retry_and_digest_bound_workbook` | Live loopback Ollama completed the browser case and passed result validation. | PASS |
| Execute real cloud model | Same dispatch, pinned Groq `openai/gpt-oss-20b` | `POST /analysis/run` | Cloud mode with fresh human approval | `test_model_modes_reservation_retry_and_digest_bound_workbook` | Approved synthetic probe with supplied credential returned HTTP 403. A successful end-to-end Groq run remains unverified. | BLOCKED |
| Independent result and accounting validation | `analysis_validation.validate_result`, `accounting.compute_totals/post_invoice`, `reports.build_workbook` | `POST /analysis/run`, `POST /workbook` | Analysis status, workbook preview | `test_analysis_validation`, `test_contracts`, `test_invoice_smoke` | Browser downloaded a workbook after live local validation. Financial statements remain provisional. | PASS |
| Individually authorized restoration | `Workflow.approve_analysis/prepare_workbook`, `privacy.identity_fields` | `POST /analysis/approve`, `POST /workbook` | Separate choices for reference, supplier/customer names and fiscal IDs | `test_restoration_is_individually_authorized_and_local` | Browser restored the selected reference. Tests verified that selecting a supplier name leaves reference, customer name and fiscal IDs out, and that bank restoration is rejected. | PASS |
| Exact workbook approval, release and download | `Workflow.approve_workbook/release_workbook/download_workbook` | `/workbook/approve`, `/workbook/release`, `/workbook/download` | Preview, approve, release and download | `test_model_modes_reservation_retry_and_digest_bound_workbook`, `test_modified_encrypted_workbook_is_rejected_after_release` | Chromium downloaded the approved workbook after both gates. | PASS |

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

**Regression**: 68 tests passed with `COMPTAFLOW_REQUIRE_LIVE_OCR=1`, Poppler and Tesseract enabled. The synthetic Chromium run took 17.2 seconds including the eight format uploads and live local Excel release. Groq remained blocked by HTTP 403.

**Remaining architecture work**: The tool registry describes typed operations but does not expose a free-running model tool executor. Intake uses deterministic request interpretation and a local-mode recommendation. Source candidates are limited to evidence-backed values in supported visual layouts. The two raster parser implementations still coexist and require a future consolidation if all historic labelled layouts must be accepted by the same browser path.
