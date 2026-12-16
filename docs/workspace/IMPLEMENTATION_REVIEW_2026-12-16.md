# SIRI implementation review for December 16, 2026

This review follows the 49 items in [the original backlog](../../BACKLOG.md) in order. Use the [workspace walkthrough](QUESTIONS_AND_DEVICES.md) to reproduce the workflow. The public site release at `705d523` describes the plan as it stood before this implementation.

## What the checks establish

A local check means the specific behavior described below was exercised. It does not imply owner acceptance, a deployed app, complete scientific verification, or an independent demonstration of self-improvement. Public examples reached live services using a temporary ledger, synthetic identities and disposable operator approvals. Other tests simulated provider errors and denied requests. No production identities, private conversations or production permissions were used.

| # | Requirement | Observed behavior and limits |
| --- | --- | --- |
| 1 | Life of a question | Retained the original turn, objective, records, options, actions, measurements, check-ins and corrections across reload. Exercised resolution, suspension, resumption and retirement. |
| 2 | PDF | Read the original text and page number from an exported PDF. Scans rely on local image recognition. |
| 3 | Word | Read DOC and DOCX files made with an office suite. Legacy DOC support targets the Word 97–2003 main story. |
| 4 | Excel | Read XLS and XLSX, preserving sheet and cell references. A two-row example summed to 15 g in Chat. |
| 5 | PowerPoint | Read a generated PPTX and located the text on slide 1. |
| 6 | HTML | Extracted visible text and excluded embedded scripts. |
| 7–12 | JPEG, PNG, WebP, HEIC, GIF, TIFF | Recovered the same printed test identifier from each format. Sampled animations and multi-page images have limited coverage. |
| 13 | Camera | Captured and attached a still using a simulated Chromium camera with permission. Physical camera acceptance remains open. |
| 14 | OCR | Located the printed identifier in Chat using local recognition. |
| 15 | Scene recognition | Identified an eagle, owl, penguin and zebra in local example images. Returned no confident label for a parrot and a flower. |
| 16–19 | MP4, MOV, AVI, WebM | Read generated clips in Chat and reported time-stamped changes. Recognition depends on the codec and sampling interval. |
| 20 | Recorded audio | Detected a 440 Hz tone and transcribed a synthesized spoken sentence. |
| 21–22 | Live video and microphone | Browser test captured changes and audio observations before stopping and attaching. Used simulated inputs. Short actions can fall between samples. |
| 23 | Web search | A signed Wiby search for astronomy returned five HTTPS results. MediaWiki returned five matches. DuckDuckGo gave no usable results on the signed path. Brave was tested with a fixture only. |
| 24 | Supplied page | Retrieved the USDA API guide and a Crossref documentation page over HTTPS. Missing publication dates stayed unknown. Tested HTML metadata, JSON-LD and rejected destinations separately. |
| 25 | Publications | Europe PMC and Crossref each returned five dated matches. Europe PMC was intermittently unavailable. A title or DOI alone does not establish a finding. |
| 26 | Nutrition database | A USDA search for oats returned five dated records with nutrient data. Distinct foods, brands and preparations need separate assessment. The package portion does not establish the nutrient basis. |
| 27 | Dates | Flagged absent dates separately from retrieval time. A search snippet may need a second, approved visit to the original page. |
| 28 | Independent sources | Flagged common DOI, canonical address, duplicated text and same-host results. Distinct hosts alone do not prove independence. |
| 29 | Conflicts | Flagged disagreeing quantities for the same label and unit. Compared simple direction-of-change statements. Free-form findings and methodology need review. |
| 30–32 | Suggestions, clarification and goals | Tested a local model proposing alternatives for a scheduling problem. Saved assumptions, constraints, success criteria, baseline, target, deadline and missing evidence. |
| 33–35 | Records, totals and gaps | Linked the food log to rows and units. Tested period selection, missing data and inconsistent units. A subtotal only describes the included records. |
| 36 | Research alternatives | A browser submitted an approved classroom scheduling query to Crossref. Saved the returned records and linked their Markdown report to a trial option. The user still needs to test the option. |
| 37 | Alternatives | Generated suggestions with an installed model, then compared two user-entered options and their trade-offs. |
| 38 | Independent tests | Recomputed a prediction from a separate record. File identity and duplicate checks cannot establish independence of every experiment. The reviewer confirms comparability. |
| 39 | Ranking | Evaluated the declared constraints, cost ceiling, evidence status, projected gap and cost. The user chose the trial. |
| 40–41 | Schedule and monitor | Recorded responsible person, method, resources, due date, obstacles, next investigation and optional retained sensor. Missing evidence kept the review pending. Reminders work while open and catch up on return. |
| 42 | Outcome | Compared the observation against the baseline and target. Recorded an outcome, the remaining gap and the decision. A user-attested observation is labeled separately from a recalculation. |
| 43 | Permission to learn | Reused a refutation only for a matching file and topic after opt-in. Tested forgetting. Preferences, goals, reported claims and evidence remain distinct. This workflow grants no sharing or training permission. |
| 44 | Investigate mistakes | Reproduced the local model reporting only the first freight entry. Recomputed the full matching set, preserved the disputed response and added a replay action. This diagnostic covers a specific error class. |
| 45 | Answers beyond evidence | Flagged absent records, untraced quantities, missing citations and overconfident wording. These checks can miss unsupported prose. |
| 46 | Attribution | Traced a quotation to an exact line, corrected the wording and returned an unmatched revision to unresolved. Linked answers carry correction notices. |
| 47 | Predictions | Stored expected values before review. Calculated error for a comparable result at or after the intended horizon. Explanations remain hypotheses. |
| 48 | Regression checks | Tested the arithmetic correction against fresh two-row examples and protected controls. The local rule corrected 12 errors, lost zero correct answers and left 24 invalid-input controls unpromoted. This is a limited test of the rule. No general model update was adopted. |
| 49 | Revisit uncertainty | New evidence or a correction flags affected questions. A changed finding can reopen a resolved question. Stopped questions do not generate active reminders. |

## Reproducible checks

Run these in the SIRI checkout with the locked development dependencies. The browser scripts need Playwright and disposable browser profiles. For the follow-up browser test set `SIRI_TEST_ORIGIN` to a disposable loopback workspace with a trailing slash.

```sh
uv lock --check
.venv/bin/ruff check src tests
.venv/bin/mypy src tests
.venv/bin/pytest
node tests/workspace/analysis.cjs
node tests/workspace/reasoning.cjs
node tests/workspace/followup.cjs
```

The isolated release run passed 407 Python tests with the optional JWT library available. The browser follow-up exercise passed in Chromium, Firefox and WebKit. Additional local checks used an installed model, office files, recorded media and the operating system's example animal images.

### Live research and signed private work

The following optional tests create a temporary database and test identities. The public research test makes one request per listed source with fixed public examples. The other tests require Chromium. Use an installed local chat model for `--real`. Without that flag the chat response comes from a test function.

```sh
.venv/bin/python tests/run_public_research.py
.venv/bin/python tests/run_private_workspace.py --real --research
.venv/bin/python tests/run_private_workspace.py --real --https
```

The HTTPS test pins a temporary certificate to a disposable local endpoint. The phone-sized browser, two laptop profiles and Python server used separate signing keys on one computer. A paired browser updated its stale approvals. The sending browser received an encrypted computation, withdrew one worker, ran a separate custom sorting task, and got two replies from an installed model. The worker checked that the second turn included the first. A new chat stayed local. The browser checked that submitted request bodies did not contain the sample question, private input values or device secrets in plaintext.

The signed queue test assigned simultaneous work to all four devices under one owner, withdrew one and collected results from the other three. A second owner could neither discover those workers nor submit to them. Tests also covered replay, busy workers, cancellation, late replies, lock and revocation. The separate community scheduler rejected an attempt by one owner's laptop to verify that owner's server result.

### What still needs independent acceptance

- Enroll the owner's actual laptops, server and phone with current network approvals. Confirm interruption, resume, hardware limits and sensor behavior on the intended operating systems. Test live camera and microphone permission denial, recording and backgrounding.
- Check production research credentials, provider limits and a known disagreement with independent evidence. The available publication services can fail temporarily. Searches never switch providers without a separate user decision.
- Evaluate more complex documents, calculations, source families, designs and competing causal explanations. Preserve unresolved cases when an independent check is unavailable.
- Assess any proposed model change on separately controlled, held-out cases under the project's existing evaluation and release process. These local results support bounded correction and follow-up. They do not establish a general improvement across model generations.
