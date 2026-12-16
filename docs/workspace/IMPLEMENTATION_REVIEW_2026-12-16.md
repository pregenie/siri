# SIRI implementation review for December 16, 2026

This review follows the 49 items in [the original backlog](../../BACKLOG.md) in order. Use the [workspace walkthrough](QUESTIONS_AND_DEVICES.md) to reproduce the workflow. The changes are in the local SIRI checkout. The public site release at `705d523` describes the plan as it stood before this implementation.

## What the checks establish

A local check means the specific behavior described below was exercised. It does not imply owner acceptance, a deployed app, complete scientific verification, or an independent demonstration of self-improvement. External provider responses were simulated. Live service sessions were absent. The permission checks remained in force.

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
| 23 | Web search | Implemented a signed, one-query search. Test used a synthetic operator session, the real verification checks and a simulated search response. Live search remains open. |
| 24 | Supplied page | Parsed title, canonical source, publication date and visible text locally. Verified rejection of unsupported destinations. Live retrieval remains open. |
| 25 | Publications | Extracted article title, DOI, abstract and publication date from a Europe PMC fixture. Live query remains open. |
| 26 | Nutrition database | Extracted food identity and nutrient units from a USDA fixture. Live query and confirmation of serving basis remain open. |
| 27 | Dates | Flagged absent dates separately from retrieval time. A search snippet may need a second, approved visit to the original page. |
| 28 | Independent sources | Flagged common DOI, canonical address, duplicated text and same-host results. Distinct hosts alone do not prove independence. |
| 29 | Conflicts | Flagged disagreeing quantities for the same label and unit. Compared simple direction-of-change statements. Free-form findings and methodology need review. |
| 30–32 | Suggestions, clarification and goals | Tested a local model proposing alternatives for a scheduling problem. Saved assumptions, constraints, success criteria, baseline, target, deadline and missing evidence. |
| 33–35 | Records, totals and gaps | Linked the food log to rows and units. Tested period selection, missing data and inconsistent units. A subtotal only describes the included records. |
| 36 | Research alternatives | Options can reference retained files and approved search results. Live provider use remains open. |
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

The local development run passed 406 Python tests and static type checking on 298 source files. The follow-up browser exercise passed on Chromium, Firefox and WebKit. Additional local checks used a real installed model, generated Office documents, recorded media and the operating system's example animal images. The four-device test used scheduler records, with separate assignments and withdrawal under one owner. The scheduler rejected an attempt by that owner's other laptop to verify the server result.

## Remaining evidence

- Exercise all four live research providers under approved, revocable service sessions. Confirm the results, citations, publication dates and behavior when service limits are reached. Inspect a known case of conflicting findings.
- Test actual cameras and microphones on intended devices, including denial, interruption, backgrounding and restart. Test physical network enrollment separately from scheduler behavior.
- Evaluate more complex calculations, source families, designs and competing causal explanations with independent references. Preserve unresolved cases when an independent check is unavailable.
- Assess any proposed model change on separately controlled, held-out cases under the project's existing evaluation and release process. These local results support a bounded correction and follow-up workflow. They do not establish that a successor model improves across generations.
