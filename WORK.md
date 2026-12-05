# ComptaFlow AI work log

Update this file in each pull request that changes the status of a backlog item or the verification evidence. Keep incomplete issues open and record the acceptance checks they still need.

## Remaining work

| Issue | Remaining |
|---|---|
| [#1](https://github.com/assali-mohamed-ali/cmptaflow/issues/1) Demo runtime | Pin the presentation laptop configuration. Verify OCR languages, Ollama structured output, and one approved synthetic cloud request. |
| [#3](https://github.com/assali-mohamed-ali/cmptaflow/issues/3) Storage and workflow | The SQLite store covers authenticated client scope, encrypted request and extraction artifacts, exact-batch verification, versioned commands, leases, and atomic audit through VERIFIED. Wire these commands into HTTP and browser flows, persist source and revision data, and add downstream transitions, dispatch recovery, and key lifecycle management. |
| [#4](https://github.com/assali-mohamed-ali/cmptaflow/issues/4) Intake | Connect the tested JSON parser and missing-role checks to a persisted case intake screen and same-case uploads. |
| [#5](https://github.com/assali-mohamed-ali/cmptaflow/issues/5) Invoice verification | Add authenticated source comparison and durable correction history. Enforce exact revision approval before advancing the persisted workflow. |
| [#6](https://github.com/assali-mohamed-ali/cmptaflow/issues/6) Privacy | Persist maps and bind them to revisions. Add privacy risk review and scan the exact provider request after dispositions are applied. |
| [#7](https://github.com/assali-mohamed-ali/cmptaflow/issues/7) Fraud review | Persist findings and reviewer decisions. Connect review to posting eligibility through the workflow and UI. |
| [#8](https://github.com/assali-mohamed-ali/cmptaflow/issues/8) Model dispatch | Implement local and cloud adapters, mode-specific approval, one-shot dispatch, and recovery after uncertain delivery. |
| [#9](https://github.com/assali-mohamed-ali/cmptaflow/issues/9) Analysis validation | Integrate the validator with persisted responses and enforce the controlled retry with fresh cloud approval. |
| [#10](https://github.com/assali-mohamed-ali/cmptaflow/issues/10) Excel release | Implement scoped restoration, the seven-sheet workbook, preview, digest-bound final approval, and download. |
| [#11](https://github.com/assali-mohamed-ali/cmptaflow/issues/11) Document formats | Add bounded PDF, OCR, image, and XML ingestion with source previews. |
| [#12](https://github.com/assali-mohamed-ali/cmptaflow/issues/12) Fraud history | Connect the tested history rules to persisted verified records and the review UI. |
| [#13](https://github.com/assali-mohamed-ali/cmptaflow/issues/13) Acceptance | Run A1–A14 through the normal entry points. Cover restart recovery, races, audit failures, unauthorized mutations, workbook safety, and both live model modes. |
| [#14](https://github.com/assali-mohamed-ali/cmptaflow/issues/14) Submission | Rehearse on the demo laptop, measure impact, verify jury access, inspect the deck and packaging, and confirm submission. |
| [#15](https://github.com/assali-mohamed-ali/cmptaflow/issues/15) Second XML profile | Add an additional profile once a representative synthetic fixture is available. |
| [#16](https://github.com/assali-mohamed-ali/cmptaflow/issues/16) OCR layout | Add an additional synthetic layout and verify its evidence anchors and correction path. |

## Verified components

The shared contracts and TND accounting oracle are implemented in [PR #17](https://github.com/assali-mohamed-ali/cmptaflow/pull/17). The merged component changes cover JSON intake, revision verification, privacy projection, fraud screening and history, and analysis validation.

The T03 branch passed 32 local tests using `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests`. Live models, OCR, browser flows, and end-to-end acceptance still require verification.
