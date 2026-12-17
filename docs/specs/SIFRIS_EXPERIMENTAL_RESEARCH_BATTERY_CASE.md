# Sifris experimental research and apparatus control

**Battery case study · Proposed design, 17 December 2026 · Reviewed against Sifris f1bd632**

For the implemented workflow across fields, see [Investigations in Sifris](../workspace/INVESTIGATIONS.md). The battery example uses matched simulations. Apparatus control and site qualification below remain proposals.

Companion to the [distributed work and community learning contract](SIFRIS_DISTRIBUTED_WORK_AND_COMMUNITY_LEARNING.md) and the [community invention program](SIRI_COMMUNITY_INVENTION_PROGRAM.md). This is an analysis of capabilities and gaps. It grants no authority to operate equipment.

## The research question

Can we change a battery component so a cell supplies more useful energy over its working life at an acceptable cost, size, mass and manufacturing yield, while meeting every required safety and reliability condition?

Define a reference cell, use profile, environment, end-of-life criterion, budget and minimum useful improvement before running comparisons. A stronger early measurement may justify another experiment. A claim about lifetime performance needs the agreed lifetime evidence.

**The battery and the apparatus are two linked design projects.** The battery team needs reproducible specimens. The apparatus team must demonstrate that the equipment can make the intended changes consistently and measure their effects. A change to either can change the result.

| Design record | What must remain distinguishable |
|---|---|
| Battery candidate | Intended material system, geometry, component specifications, model assumptions and predicted trade-offs |
| Apparatus and process | Qualified equipment capabilities, process revision, tooling, measurement range, calibration, independent protections and authorized procedures |
| As-built specimen | Unique ID, component lots, actual measured properties, deviations, preparation history and the apparatus revision used |
| Experiment | Reference and candidate IDs, assignment and replication plan, prediction, uncertainty, primary outcome, stopping conditions and validation method |
| Evidence | Instrument identity, units, event and arrival times, quality flags, gaps, raw record reference, computed summaries and any excluded data |
| Decision | What changed, strongest competing explanation, outcome against the baseline, unresolved uncertainty, next test and the condition for reopening |

## Where Sifris fits

| Phase | Existing foundation | Addition needed |
|---|---|---|
| Set the objective | [Question follow-up](../workspace/QUESTIONS_AND_DEVICES.md) and [research allocation](../../src/siri/research/allocator.py) | Campaign record with multiple objectives, hard limits and separate compute, material and facility budgets |
| Simulate | [Pool jobs](../../src/siri/pool/state_machine.py), worker policies and independent verification | Validated materials and cell simulators, compatible input parameters, uncertainty estimates and a reproducible comparison to reference measurements |
| Prepare and test | [Invention design](SIRI_COMMUNITY_INVENTION_PROGRAM.md) and [physical trial records](../../src/siri/observations/trials.py) | Manufacturing specifications, sample tracking, a qualified laboratory gateway and a physical run state machine |
| Observe | [Live observation contract](SIRI_REAL_TIME_CONTRACT.md), [calibration](../../src/siri/observations/calibration.py), [measurement binding](../../src/siri/observations/system_model.py) and [units](../../src/siri/observations/units.py) | Bench-specific adapters and validated derivations linking each stream to the right specimen, procedure and instrument channel |
| Learn | [Outcome analysis](../../src/siri/research/outcome_learning.py), [Protocol 001](SIRI_SELF_IMPROVEMENT_PROTOCOL_001.md) and [release control](../../src/siri/release/state_machine.py) | Connect delayed physical outcomes to the next design decision. Evaluate the design, the simulator and the experiment-selection policy separately. |

The physical trial controller can record a prediction before a later outcome and score a threshold decision. Live is observation-only. Neither is a controller for fabricating battery components. The hosted chat preview has no laboratory privileges.

## One campaign, three clocks

**1. Simulate and select.** Work proceeds as compute becomes available. Different machines can screen compatible candidate materials, model cell performance, estimate degradation, assess manufacturability and challenge the assumptions independently. A tool such as [PyBaMM](https://pybamm.org/) can support cell-level simulations where the model and input parameters are valid. A novel material may first require a different model or measured parameters. Record out-of-domain candidates as uncertain.

Use a common interface for units, assumptions, model versions and uncertainty. Combine compatible outputs through their physical relationships. Keep disagreement visible. Preserve the candidates that offer different trade-offs. Select a promising improvement, an informative alternative and an unchanged reference when resources permit. Rank tests by their expected ability to change the decision per unit of time, material and cost.

**2. Build and measure.** A qualified site schedules a physical run only when equipment, materials, staff, authorization and protective systems are ready. Commit the prediction and acceptance criteria before results are visible. Prepare and uniquely identify the specimens. Check the actual build against the proposed design before attributing the measurements to it. Balance comparisons across batches and instrument channels. If apparatus and design both change, include a reference on both setups or report the cause as unresolved.

**3. Observe and reconsider.** Instruments record at the rate required by the experiment. Local processing checks data quality and derives approved summaries. An anomaly triggers local review immediately. A valid interim result can reprioritize simulations. Completed tests and independent replications update the evidence for accepting a design. New model parameters are fitted only when the evidence justifies it. Keep incomplete lifetime tests visible as pending.

### Example decision after the first run

Suppose simulation favors A, while B has greater uncertainty. A shows a better initial reading but its apparent advantage occurs only on one test channel. The right next experiment may be to repeat the reference and A across channels. If the advantage follows the channel, investigate calibration. If it follows the specimen across independent builds, advance A to longer testing. If a lifetime result later contradicts the early ranking, retain that failure, revise the prediction model and rerank the remaining options. No new material is needed to learn from the first discrepancy.

## Authority for physical work

The research network may **propose** an experiment. A qualified site decides whether to **admit** it. Only its validated local control system may **execute** an approved procedure. The site must be able to refuse the proposal, pause intake and retain exclusive local stop authority.

* Register a versioned equipment capability with reviewed procedures, allowed operating bounds, required checks, monitored signals, evidence of qualification and the authority that approved it. Evaluate [SiLA 2](https://sila-standard.com/standards/) or [OPC UA](https://opcfoundation.org/about/opc-technologies/opc-ua/) where instruments support them.
* Require independent protective functions and a site-defined safe response to communication loss, stale critical signals, equipment faults or local intervention. A remote model cannot override these protections. A qualified site must determine the safe response for each operation. See [HSE guidance on control and protective systems](https://www.hse.gov.uk/comah/sragtech/techmeascontsyst.htm).
* Track proposed, approved, reserved, running, interrupted, completed, quarantined and verified states separately. If a command acknowledgement is lost, reconcile the site log and physical specimen before continuing. Never assume that a physical action can be retried or rolled back like a software job.
* Keep raw high-rate streams and real-time control at the bench. Share authorized summaries, anomalies, references and uncertainty. Permit targeted retrieval of original evidence for independent review. Record any data lost to connection or storage limits.
* The first apparatus experiments should use a simulator and a nonhazardous test fixture. A new process, instrument, material class or operating range requires separate site qualification. No self-modification of operating limits.

## First demonstration and evidence of success

1. **Replay existing data.** Hide later outcomes. At each decision time let Sifris use only evidence then available. Compare its choices with a fixed testing schedule under the same resources.
2. **Run a virtual laboratory.** Use simulated instruments with known faults. Require correct handling of delayed data, missing values, drift, duplicate events, cancellation and ambiguous completion.
3. **Observe a qualified bench.** Compare forecasts to real outcomes while operators retain all physical control. Verify specimen identity and independent measurement.
4. **Allow supervised execution.** Start with one reviewed, low-risk procedure on a qualified fixture. Demonstrate local refusal, independent stop, loss of network and recovery without duplicate action before considering wider authority.
5. **Test transfer.** Have a second qualified site reproduce the candidate on fresh specimens. Compare useful performance, uncertainty, time to verified decision, material consumed, failed builds, internet traffic and cost against the baseline.

**Keep three scorecards.** Did the physical product improve? Did the simulator predict unseen outcomes more accurately? Did the research system reach a reproducible answer with fewer resources on a fresh problem? Improvement in one does not prove improvement in the others.

This pattern already has experimental precedents. [Attia and colleagues](https://www.nature.com/articles/s41586-020-1994-5) used predictions from early cycles to guide the choice of charging protocols. [The Clio study](https://www.nature.com/articles/s41467-022-32938-1) combined robotic electrolyte experiments with an optimizer and checked selected formulations in pouch cells. They illustrate different parts of the proposed system.

The objective, evidence, scheduling and decision records transfer to materials research, software testing and other research settings. Each domain needs its own validated tools, outcome measures, oversight and authorization. A software sandbox or battery-lab approval confers no authority for biomedical experimentation.
