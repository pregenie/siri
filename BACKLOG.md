# SIRI implementation backlog

## Local implementation review · December 16, 2026

All 49 requirements have implementation work in this checkout. A check records that the specific local case in the [verification table](docs/workspace/IMPLEMENTATION_REVIEW_2026-12-16.md) passed. Five items remain unchecked pending live, authorized research. Camera and microphone checks used simulated devices. Arithmetic, source comparison and learning checks cover bounded cases. General truth determination, physical device acceptance and successor-model improvement require further evidence.

Follow the [questions and devices walkthrough](docs/workspace/QUESTIONS_AND_DEVICES.md) to exercise the workflow.

## Fundamental design requirement for the life of a question

- [x] Implement a continuous process from the original question through resolution, suspension or retirement. Keep the objective, evidence, decisions, outcomes and next review connected across sessions.

**The user's objective determines when the work is complete.** An evidence-backed answer can satisfy a request for information. When the user wants to change an outcome, the answer begins the work of testing a solution and following up.

1. **Record the question** in the user's own words.
2. **Determine the objective** and agree on what would count as success.
3. **Establish what is already known** and distinguish supported findings, refuted claims and assumptions.
4. **Identify what is missing** and explain which uncertainties could change the answer or decision.
5. **Acquire permitted additional evidence** from the user, observations, records or authorized research.
6. **Develop possible solutions** that address the objective and respect the user's constraints.
7. **Evaluate and compare solutions** against the evidence, requirements and trade-offs.
8. **Present findings and recommendations.** Explain the reasoning and remaining uncertainty. For a selected solution, agree on actions and a review date or trigger.
9. **Measure outcomes.** Return at the agreed review, compare results with the starting point and target, and report progress and any remaining gap.
10. **Reconsider when new evidence becomes available.** Revisit affected steps, explain what changed and revise the plan as needed. Keep active questions scheduled for review while work remains.
11. **Resolve, suspend or retire the question.** Resolve when evidence shows the objective was met. Suspend with a reason and a condition for resuming. Retire when the objective no longer applies or the user ends the effort. Stop follow-ups on retired questions.

## Document attachments in Chat

Allow users to attach these files directly and ask questions about their contents without converting them first.

- [x] PDF (`.pdf`)
- [x] Word (`.doc`, `.docx`)
- [x] Excel (`.xls`, `.xlsx`)
- [x] PowerPoint (`.pptx`)
- [x] HTML (`.html`)

## Image attachments and camera captures in Chat

Allow users to attach each image format directly and ask questions about its visual content. SIRI should process the image without requiring the user to convert it first.

- [x] JPEG (`.jpeg`, `.jpg`)
- [x] PNG (`.png`)
- [x] WebP (`.webp`)
- [x] HEIC (`.heic`)
- [x] GIF (`.gif`)
- [x] TIFF (`.tif`, `.tiff`)
- [x] Live camera — with permission, let users capture an image and attach it to a question for processing.

### Processing for both attached images and camera captures

- [x] Visible text recognition (OCR) — extract text and use it to answer questions about the image.
- [x] Scene recognition — identify objects and surroundings and use those observations to answer questions about the image.

## Video and audio in Chat

Let users attach recordings directly and ask questions about what happened over time. Process the visuals and any accompanying audio without requiring users to convert the files first.

- [x] MP4 (`.mp4`)
- [x] MOV (`.mov`)
- [x] AVI (`.avi`)
- [x] WebM (`.webm`)
- [x] Recorded audio attachments — process speech and other sounds in uploaded audio files.
- [x] Live video — with permission, follow actions and changes across camera frames to answer questions about what happened.
- [x] Live microphone — with permission, process speech and other sounds as they occur to answer questions about what was heard.

## External research and source evaluation

Use authorized network access to gather evidence for a question and show how the sources support or challenge the answer.

- [ ] Search the internet for information relevant to the question.
- [ ] Retrieve and analyze a website from a URL the user supplies.
- [ ] Search scientific publications for relevant studies and findings.
- [ ] Consult a nutritional database for food and nutrient data.
- [x] Check when each external source was published and flag missing dates.
- [x] Compare independent external sources and identify when several rely on the same original evidence.
- [x] Identify conflicting findings and explain where the sources disagree and what remains uncertain.

## Problem solving and follow-up

When the user wants help carrying out a solution, keep the original question, objective, evidence, plan and reviews together across sessions. Let the user reopen the plan at any time to see what changed and what is due next.

### Understand the problem

- [x] Generate initial suggestions and identify the assumptions behind them.
- [x] Ask clarifying questions that could change the recommendation.
- [x] Establish the user's objective, starting point, constraints, target and time frame. Agree on what would count as success.
- [x] Examine supplied records such as a food log and link observations to the original entries.
- [x] Calculate relevant totals and show the inputs, units, time period and calculation.
- [x] Identify missing information, explain why it matters and give the user a way to supply it.

### Evaluate possible solutions

- [ ] Research possible solutions using permitted sources and record the evidence for each.
- [x] Develop alternatives and explain how each would work, what it requires and its trade-offs.
- [x] Independently validate each option against separate evidence, reproducible calculations or a suitable test. Flag unverified claims.
- [x] Rank options against the agreed requirements, explain the ranking and let the user select a solution.

### Put the solution into practice and review it

Turn the selected solution into a saved action plan. For each step, show what to do, how to do it, who will do it, what resources are needed and when it is due. Provide a place to log results, attach evidence and report obstacles.

- [x] Schedule further investigation and check-ins with the user. Save the next review date or trigger, what to investigate and how to reach the user. Let them reschedule, pause or stop follow-ups.
- [x] Monitor the selected solution. When a review is due, reopen the plan, gather permitted observations and ask what worked, what changed and what got in the way. Keep the review pending if evidence is missing.
- [x] Measure whether the original problem was solved. Compare the latest result with the starting point and target, show progress and the remaining gap, and record whether to continue, revise, investigate alternatives or close the plan. Set the next review for ongoing work.

## Learning from conversations and outcomes

- [x] Enable learning across conversations with the user's permission. Separate personal preferences and goals from factual claims made by the user or SIRI. Let users inspect, correct and forget what SIRI learned. Require separate permission to share private material or use it for model training.
- [x] Investigate evidence handling errors. Reproduce the error, identify what went wrong and test whether the correction prevents it from recurring.
- [x] Detect when SIRI answered beyond the available evidence. Record what is missing and what would resolve the question.
- [x] Correct attribution errors. Trace claims to original evidence, identify copied sources and update affected answers.
- [x] Compare predictions with verified outcomes at the intended time. Investigate errors and distinguish the observed result from explanations of its cause.
- [x] Test for blind spots and regressions on fresh cases before adopting a change. Measure both errors corrected and previously correct answers lost.
- [x] Schedule investigation of unresolved questions and follow-up on proposed solutions. Save the next review date or evidence trigger, revisit the original conversation and report what changed, why and what remains open.

### How SIRI should decide what to learn

For each factual claim, record its source, scope, date and what could disprove it. Check it against independent evidence, a reproducible calculation or a verified outcome. Repetition, confidence and agreement within the conversation do not establish truth.

| Finding | How to use it in future conversations |
|---|---|
| Supported | Reuse the finding within the conditions the evidence covers and show the basis for it. |
| Refuted | Retain the claim with the evidence that disproved it. Prevent repetition as fact and explain the error. Verify any proposed replacement separately. |
| Unresolved | Keep the question open when evidence is missing, inconclusive or conflicting. Record what to check next. |

When new evidence changes a finding, preserve the reason for the correction, revisit dependent recommendations and alert the user if their plan is affected.

**Example.** If a file contains just two protein entries of 6 g and 9 g, SIRI can refute a reported file total of 20 g and verify a total of 15 g. The person's actual daily intake remains unresolved unless the file covers everything they consumed.
