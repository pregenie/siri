# SIRI first-use walkthrough

Use this checklist with someone who has never used the workspace. Try the same tasks on a desktop and a phone. Use a fresh profile, synthetic files and a test node. Ask permission before using a physical sensor. Give the participant only the task in the first column. Record their first choice, actions, any repeated attempts and whether they understood what was saved or sent.

## Tasks

Count taps or clicks inside SIRI. Count Send or Enter as one action. Record operating system permission prompts, file selection, typing, equipment pairing and sign-in separately. The counts below describe intended routes from the stated starting point. Actual first-use observations are open.

| Give the participant this task | What to check | Short route |
| --- | --- | --- |
| Ask what time it is | The reply identifies the device clock and needs no model | Type and Send |
| Find the total protein in a test food log | Use the [two-row CSV](QUESTIONS_AND_DEVICES.md#try-a-question-through-resolution). Check for 15 g and a limit on what the total means | Paperclip, choose file, ask and Send |
| Check the calculation against the rows | A local recalculation identifies the contributing lines. It gives no assurance about the completeness of the log | Verify |
| Save the answer and open it twice | One report stays in Library. Reopening it from another chat leaves that draft intact | Save, close, Library, report |
| Keep a Markdown copy on this computer | The file includes readable sources and the scope of the answer | Download Markdown |
| Try live readings on this device without signing in | Start from a new chat with a detected sensor. Observe a changing reading and a visible Stop control | Monitor shortcut, Start preview |
| Find the recent range without keeping a recording | The snapshot stays temporary and the draft remains intact | Analyze |
| Keep only the readings that come next | Earlier preview samples disappear. Only later samples survive a reload | Keep future readings, Keep locally |
| End one stream while another runs | Other streams stay active. Hiding the page ends capture | Stop on the chosen input |
| Return to the original question next week | Check the displayed date. A reminder never authorizes outside research | Follow up, Add to My work |
| Record whether a change worked | Open the due item. A missing observation leaves an open review. Evidence and the original target determine resolution | My work, Open question, Log a result |
| Find outside evidence without sending a private conversation | First try as a guest. Then use a verified test node with an approved provider. Check which exact terms would leave the device | Research, review or edit terms and destination, Approve and search once |
| Teach a preference, then remove it | A preference is personal. A checked false total remains refuted. Reuse requires explicit selection | Remember, Save and check, Forget |
| Use one of your approved computers for a question | Check status, approval, which device answered and that a new chat starts locally | My devices, Use my devices for this chat |
| Find help or an advanced control | Look for the guide, command line, learning controls and community resources | Settings or My devices |

## What has been exercised

[Guest browser tests](../../tests/workspace/journeys.cjs) use an isolated profile with a simulated microphone and a two-channel serial device on a disposable node and a standalone export. [Stream lifecycle tests](../../tests/workspace/lifecycle.cjs) cover denial, timeout, interruption and cleanup. [Follow-up tests](../../tests/workspace/followup.cjs) cover evidence, plans, correction and review. [Private device tests](../../tests/workspace/personal.cjs) exercise signed routing, withdrawal and continuity. See the [workspace test commands](README.md).

## First-use observations

| Device and browser | Task | First choice and action count | Outcome and what was unclear |
| --- | --- | --- | --- |
| Desktop | All | Pending | No participant session recorded |
| Phone | All | Pending | No participant session recorded |

After each session, prioritize any unexpected transmission, retained preview, lost draft, incorrect result or inaccessible stop control. Then address steps that caused participants to stall or backtrack. Repeat the affected tasks with a fresh profile.
