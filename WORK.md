# ComptaFlow AI work log

Update this file in each pull request that changes the status of a backlog item or the verification evidence. Keep incomplete issues open and record the acceptance checks they still need.

## Remaining work

| Issue | Remaining |
|---|---|
| [#1](https://github.com/assali-mohamed-ali/cmptaflow/issues/1) Demo runtime | Groq returned HTTP 403 for both the approved synthetic smoke request and the read-only model lookup. A successful live request remains pending provider access. |
| [#8](https://github.com/assali-mohamed-ali/cmptaflow/issues/8) Model dispatch | Verify the approved workflow against live Groq transport. Cloud approval, one-shot dispatch and recovery have automated coverage with a simulated transport. |
| [#13](https://github.com/assali-mohamed-ali/cmptaflow/issues/13) Acceptance | Repeat the acceptance run against live Groq once access works. Both live model modes are required for full acceptance. |
| [#14](https://github.com/assali-mohamed-ali/cmptaflow/issues/14) Submission | The public base repository is readable anonymously. The source archive, pitch PDF and synthetic workbook are ready for submission. Jury access to the final package, a timed manual comparison for a savings claim, and portal confirmation remain submission steps. |

## Verified components

The shared contracts and TND accounting oracle are implemented in [PR #17](https://github.com/assali-mohamed-ali/cmptaflow/pull/17). The merged component changes cover JSON intake, revision verification, privacy projection, fraud screening and history, and analysis validation.

| Issue | Verification |
|---|---|
| #1 | Python 3.12.10, Ollama 0.40.21 with the full `qwen2.5:7b` digest, Tesseract 5.5.3, the `demo-tnd-v1` accounting policy, and Groq `openai/gpt-oss-20b` are pinned in `config/demo.toml`. Live Ollama and French and Arabic OCR prerequisites passed. |
| #3–#5 | Scoped sessions, restart persistence, encrypted sources, stale revisions, audit rollback, write races, and lease expiry passed automated checks. The workspace supports case intake, same-case uploads, original source comparison, and exact revision approval. |
| #6–#7 | Persisted fraud dispositions control posting. The workflow encrypts the token map and scans the exact minimized request after exclusions. Tests verify excluded amounts stay out of the projection and stale approvals fail. |
| #8–#9 | Provider requests and replies persist with digests. Tests verify reservation before transport, timeout recovery without automatic resending, a single fresh approval for retry, and independent validation against the accounting contract. |
| #10 | The seven-sheet workbook passed release tests for reference restoration consent, spreadsheet formula safety, cross-client access denial, stale digests, and exact byte download. |
| #11, #15, #16 | JSON, both XML fixtures, a native PDF, a scanned PDF, a PNG and a second-layout French JPEG reached review. The French OCR correction preserved its original page and bounding box. |
| #12 | The same-client workflow loaded verified history from an earlier case. The history rule unit tests cover insufficient history and evidence. |

The repository passed 36 automated tests with `python -m unittest discover -s tests`.
A live Chromium rehearsal on the demo laptop took 13.9 seconds, including
browser launch and approved download. It exercised same-case uploads, a source
correction, exact revision approval, local Ollama analysis, restoration consent,
and the seven-sheet workbook release.
Review the synthetic runtime probe without a credential using
`python -m scripts.probe_demo cloud-preview`. Set `GROQ_API_KEY` only in the
runtime environment.
