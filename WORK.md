# ComptaFlow AI work log

Update this file in each pull request that changes the status of a backlog item or the verification evidence. Keep incomplete issues open and record the acceptance checks they still need.

## Remaining work

| Issue | Remaining |
|---|---|
| [#1](https://github.com/assali-mohamed-ali/cmptaflow/issues/1) Demo runtime | Groq returned HTTP 403 for both the approved synthetic smoke request and the read-only model lookup. A successful live request remains pending provider access. |
| [#8](https://github.com/assali-mohamed-ali/cmptaflow/issues/8) Model dispatch | Verify the approved workflow against live Groq transport. Cloud approval, one-shot dispatch and recovery have automated coverage with a simulated transport. |
| [#13](https://github.com/assali-mohamed-ali/cmptaflow/issues/13) Acceptance | Verify live Groq. Windows and Linux local acceptance passed with native Ollama on each platform. |
| [#14](https://github.com/assali-mohamed-ali/cmptaflow/issues/14) Submission | The public base repository is readable anonymously. The source archive, pitch PDF and synthetic workbook are ready for submission. Jury access to the final package, a timed manual comparison for a savings claim, and portal confirmation remain submission steps. |

## Verified components

The shared contracts and TND accounting oracle are implemented in [PR #17](https://github.com/assali-mohamed-ali/cmptaflow/pull/17). The merged component changes cover JSON intake, revision verification, privacy projection, fraud screening and history, analysis validation, scoped workflow storage, bounded document adapters, UBL/TEIF and CII XML profiles, model dispatch and the demo web workspace.

| Issue | Verification |
|---|---|
| #1 | Python 3.12.10, Ollama 0.40.21 with the full `qwen2.5:7b` digest, Tesseract 5.5.3, the `demo-tnd-v1` accounting policy, and Groq `openai/gpt-oss-20b` are pinned in `config/demo.toml`. Live Ollama and French and Arabic OCR prerequisites passed. |
| #3–#5 | Scoped sessions, restart persistence, encrypted sources, stale revisions, audit rollback, write races, and lease expiry passed automated checks. The workspace supports case intake, same-case uploads, original source comparison, and exact revision approval. |
| #6–#7 | Persisted fraud dispositions control posting. The workflow encrypts the token map and scans the exact minimized request after exclusions. Tests verify excluded amounts stay out of the projection and stale approvals fail. |
| #8–#9 | Provider requests and replies persist with digests. Tests verify reservation before transport, timeout recovery without automatic resending, a single fresh approval for retry, and independent validation against the accounting contract. |
| #10 | The seven-sheet workbook passed release tests for reference restoration consent, spreadsheet formula safety, cross-expert access denial, stale digests, and exact byte download. |
| #11, #15, #16 | JSON, both XML fixtures, a native PDF, a scanned PDF, a PNG and a second-layout French JPEG reached review. The French OCR correction preserved its original page and bounding box. |
| #12 | The company-scoped workflow loaded verified history from an earlier case. The history rule unit tests cover insufficient history and evidence. |

The architecture acceptance branch adds an encrypted, resumable LangGraph
coordinator. The live browser rehearsal selected scanned-PDF and JSON extraction
tools with Ollama and reached the approved Excel download. A database built
with the earlier main commit migrated without changing encrypted document
bytes. Chromium verified a source-linked candidate from a low-confidence OCR
field without changing the invoice. See [the architecture compliance report](ARCHITECTURE_COMPLIANCE.md) for
traceability, test evidence and outstanding checks.

The demo workspace runs with an expert session. Schema v3 separates expert workspaces, managed companies and dossiers and requires explicit assignment of legacy dossiers. The
`app.workflow` demo engine and the `app.workflow_store` scoped storage layer
are both retained.

## Expert-only acceptance on PR #29

- Expert sessions and company authorization protect each dossier and its signed-off workbook. Migration tests cover retired client, reviewer and worker credentials, explicit assignment, and unchanged authenticated ciphertext.
- The existing LangGraph graph now runs three distinct missions. Windows Chromium passed the full report, invoice-only, fraud-only, missing-document and isolation scenarios with live Ollama and synthetic data. All eight document variants reached review. A real Windows restart preserved an interrupted run and continued after expert verification. Node and Chromium belong to the acceptance tooling.
- Windows PowerShell setup, startup, readiness, shutdown and restart complement the Linux scripts. Ubuntu 24.04 passed 81 tests with real OCR, complete Bash lifecycle checks, a structured model probe and the Chromium rehearsal against native Ollama on the GPU. Windows also passed 81 tests with real OCR. Readiness reports database, OCR, model digest, agent and optional cloud configuration separately.
- See the architecture matrix for scenario-level evidence and open checks.

## T11 adapter verification

The adapter tests use real Poppler PDF extraction and rendering, Pillow image decoding, and both synthetic TSV and live Tesseract output. The labelled PDF and image profile uses one field per line, for example `direction: purchase` and `lines.0.gross: 119.000`. The ComptaFlow XML v1 profile is illustrated by [purchase-invoice.xml](fixtures/purchase-invoice.xml); [purchase-invoice-cf.xml](fixtures/purchase-invoice-cf.xml) covers the namespaced variant. Runtime dependencies are Poppler (`pdfinfo`, `pdftotext`, `pdftocairo`), Tesseract with the chosen OCR languages, and Pillow.

Live OCR is mandatory in the document validation workflow. [The branch validation job](https://github.com/assali-mohamed-ali/cmptaflow/actions/runs/47571492650) ran real OCR for PNG, JPEG, and scanned PDF using Tesseract 5.3.4 and English language data. `COMPTAFLOW_REQUIRE_LIVE_OCR=1` requires the real raster tests.

Review the synthetic runtime probe without a credential using
`python -m scripts.probe_demo cloud-preview`. Set `GROQ_API_KEY` only in the
runtime environment.


## Professional workspace update

The dedicated UI branch is based on PR #29. Accounting, authorization,
provider and exact workbook approvals still go through the existing workflow.
Schema v4 adds encrypted filenames, detected formats and file sizes for new
documents, and legacy dossiers remain readable. See the [interface guide](docs/WORKSPACE_UI.md)
and the [OCR benchmark](docs/OCR_BENCHMARK.md).
