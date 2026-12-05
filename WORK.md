# ComptaFlow AI work log

Update this file in each pull request that changes the status of a backlog item or the verification evidence. Keep incomplete issues open and record the acceptance checks they still need.

## Remaining work

| Issue | Remaining |
|---|---|
| [#1](https://github.com/assali-mohamed-ali/cmptaflow/issues/1) Demo runtime | Pin the presentation laptop configuration. Verify OCR languages, Ollama structured output, and one approved synthetic cloud request. |
| [#3](https://github.com/assali-mohamed-ali/cmptaflow/issues/3) Storage and workflow | The SQLite store covers authenticated client scope, encrypted request and extraction artifacts, exact-batch verification, versioned commands, leases, and atomic audit through VERIFIED. Wire these commands into HTTP and browser flows, persist source and revision data, and add downstream transitions, dispatch recovery, and key lifecycle management. |
| [#4](https://github.com/assali-mohamed-ali/cmptaflow/issues/4) Intake | Connect the tested JSON parser and missing-role checks to a persisted case intake screen and same-case uploads. |
| [#5](https://github.com/assali-mohamed-ali/cmptaflow/issues/5) Invoice verification | Add authenticated source comparison and durable correction history. Enforce exact revision approval before advancing the persisted workflow. |
| [#6](https://github.com/assali-mohamed-ali/cmptaflow/issues/6) Privacy | Connect the exact-body freezer and revision-bound maps to durable workflow storage. Supply a recorded local detector verdict and source identifiers. Verify that the live transport sends the approved bytes and that authorized restoration uses the matching map. |
| [#7](https://github.com/assali-mohamed-ali/cmptaflow/issues/7) Fraud review | Persist findings and reviewer decisions. Connect review to posting eligibility through the workflow and UI. |
| [#8](https://github.com/assali-mohamed-ali/cmptaflow/issues/8) Model dispatch | Implement local and cloud adapters, mode-specific approval, one-shot dispatch, and recovery after uncertain delivery. |
| [#9](https://github.com/assali-mohamed-ali/cmptaflow/issues/9) Analysis validation | Integrate the validator with persisted responses and enforce the controlled retry with fresh cloud approval. |
| [#10](https://github.com/assali-mohamed-ali/cmptaflow/issues/10) Excel release | Implement scoped restoration, the seven-sheet workbook, preview, digest-bound final approval, and download. |
| [#11](https://github.com/assali-mohamed-ali/cmptaflow/issues/11) Document formats | The adapters cover JSON, XML v1, UBL/TEIF, CII, labelled text PDF, scanned PDF, PNG, and JPEG. Connect the parsers and safe source previews to persisted browser intake and run A1, A2, and A13 through that path. |
| [#12](https://github.com/assali-mohamed-ali/cmptaflow/issues/12) Fraud history | Connect the tested history rules to persisted verified records and the review UI. |
| [#13](https://github.com/assali-mohamed-ali/cmptaflow/issues/13) Acceptance | Run A1–A14 through the normal entry points. Cover restart recovery, races, audit failures, unauthorized mutations, workbook safety, and both live model modes. |
| [#14](https://github.com/assali-mohamed-ali/cmptaflow/issues/14) Submission | Rehearse on the demo laptop, measure impact, verify jury access, inspect the deck and packaging, and confirm submission. |
| [#16](https://github.com/assali-mohamed-ali/cmptaflow/issues/16) OCR layout | Add an additional synthetic layout and verify its evidence anchors and correction path. |

## Verified components

The shared contracts and TND accounting oracle are implemented in [PR #17](https://github.com/assali-mohamed-ali/cmptaflow/pull/17). The merged component changes cover JSON intake, revision verification, privacy projection, fraud screening and history, and analysis validation.

The offline invoice smoke test runs JSON intake, correction, exact-revision approval, duplicate disposition, request freezing, and response validation together. It uses a synthetic model response and verifies six postings, TND 357.000 on each side, and TND 100.000 invoice profit. Use opaque document IDs because the conservative canary scan can reject IDs that match fixed request text.

The SQLite workflow tests cover client scope, concurrent commands, leases, exact-batch approval, and audit rollback.

T15 adds bounded UBL/TEIF and UN/CEFACT CII normalization with profile-specific evidence pointers and malformed-profile coverage.

## T11 adapter verification

The adapter tests use real Poppler PDF extraction and rendering, Pillow image decoding, and both synthetic TSV and live Tesseract output. The labelled PDF and image profile uses one field per line, for example `direction: purchase` and `lines.0.gross: 119.000`. The XML v1 profile is illustrated by [purchase-invoice.xml](fixtures/purchase-invoice.xml). Runtime dependencies are Poppler (`pdfinfo`, `pdftotext`, `pdftocairo`), Tesseract with the chosen OCR languages, and Pillow.

Live OCR is mandatory in the document validation workflow. [The branch validation job](https://github.com/assali-mohamed-ali/cmptaflow/actions/runs/47571492650) ran real OCR for PNG, JPEG, and scanned PDF using Tesseract 5.3.4 and English language data.

The integration of PRs #24–#27 passed all 53 local tests on Windows with Python 3.12.10, Poppler 26.09.0 and Tesseract 5.5.3 with English data. `COMPTAFLOW_REQUIRE_LIVE_OCR=1` required the real raster tests.
