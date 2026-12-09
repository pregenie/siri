# SIRI — Resource valuation and automatic settlement

This specification covers advances within the production-based transaction layer. The shared open AI can identify suitable resources, compare their usefulness and forecast results. A versioned state machine applies the same valuation and settlement rules to all participants. Members can read the rule, the maximum obligation, the resources reserved and a worked calculation before any advance is released.

## What the originator can receive

| Component | Evidence and treatment |
|---|---|
| Return of principal | Record the specific asset, quantity and condition delivered. A reusable machine can be returned. A consumable can be replaced in kind or through a productive equivalent established in advance. Count the return once. |
| Compensation for a real contribution | Recognize verified setup, transport, inspection, wear, energy, or time exclusively committed to an identifiable service. For example, a technician can earn a reserved repair service for commissioning equipment. Publish the basis, cap and evidence in advance. Compensate the contribution once, even if the same member both owns and operates the equipment. |
| Benefit from production | Allocate part of the independently verified net additional output attributable to the originator’s contribution. The rule is set before the project. The benefit is earned when the output exists and meets the promised use and quality. |

Identify the originator’s benefit before releasing the advance. For a predictable return on actual work, reserve a concrete reciprocal service. For instance, a technician who commissions a dryer can earn an equivalent maintenance visit for their own equipment. Check the scope, skill, tools and useful result of both jobs under the shared valuation rule. This benefit can be earned even if the harvest yields no surplus. Any separate production share is conditional on the measured result.

No interest accrues, simple or compound. A waiting balance, a maturity extension or a missed deadline earns no fee or premium. A fixed markup charged simply for making the advance would also violate the rule. A productive reservation has a specific service, asset and time window and can be verified. Leaving principal outstanding is never a compensable reservation. Anticipated benefits, interest substitutes and unfulfilled promises supply no backing for a new loan.

## Establish value without a buy or sell price

1. **Define the useful result.** Choose a physical unit and standard that matter to the recipient, such as kilograms of grain kept at the required grade by harvest day, machine-hours available for a specified job, or a completed repair meeting its acceptance test.
2. **Measure the resource and the alternative.** Record available quantity, capacity, quality, location, timing, labor, energy and wear. Identify the realistic outcome with the equipment and skills already available. Where one resource can substitute for another, use measured rates for the same accepted result. A resource's opportunity cost is the useful alternative it actually displaces. If outputs lack a defensible common measure, keep their physical units separate and specify the reciprocal service directly.
3. **Calculate net additional production.** Settle direct contributions once in their own units, or convert them using a documented productive equivalence. Deduct those costs and the baseline before dividing any gain. Additional output must be usable by participants within the relevant demand and delivery window.
4. **Attribute the joint gain.** For contributors whose combined inputs change output, SIRI can use the Shapley value, which averages each participant’s marginal contribution across the possible orders in which inputs are added. Freeze participant roles, baseline, quality standard and treatment of costs before predictions are revealed. Controlled comparisons can supply the missing counterfactuals. The AI can estimate them, and independent trials establish how reliable they are. This allocation is a proposed community fairness rule. Its assumptions and results are open to independent reproduction. [Shapley’s original paper](https://www.rand.org/pubs/papers/P295.html) · [Marginal-contribution formula](https://www.lamsade.dauphine.fr/~airiau/Teaching/CoopGames/2011/coopgames-7%5B8up%5D.pdf)

### Worked example — a dryer attachment

A member originates an equipment loan from stock it controls. The growers contribute a change in how they sort and schedule the grain. Assume comparable trial lots with the same original crew, equipment, weather exposure and deadline. The following illustrative figures are **additional kilograms preserved at the required grade after direct costs**. Return of the attachment and compensation for verified setup are already accounted for separately.

| Changes available over the baseline | Net additional accepted grain |
|---|---:|
| Neither change | 0 kg |
| Originator’s attachment only | 40 kg |
| Growers’ process only | 20 kg |
| Both together | 100 kg |

The originator’s equipment adds 40 kg to the original operation, or 80 kg when added to the growers’ improved process. Its average marginal contribution is **60 kg**. The growers contribute 20 kg on their own or 60 kg alongside the attachment, for **40 kg**. All 100 kg are allocated. Repayment one month later would add **zero** to either share.

If the gain is zero, there is no output share. A verified service can still earn the in-kind compensation fixed for that service. If the estimates cannot support the split, leave the disputed share open for better evidence. An allocation must fit the actual usable surplus and must never turn an estimated loss into new borrower debt. If originators need a predictable benefit before participating, the proposal can identify and reserve a specific reciprocal service for their verified contribution.

## How the automatic fallback works

Before release, show the debtor and originator the resource advanced, the fixed obligation and its units, the evidence that earns credit, the delivery window, the trigger for using a substitute, and the maximum substitute use. Also show exactly whose equipment or inventory is reserved, who can operate it if the debtor is unavailable, and when access ends. Standing permissions can authorize the entire sequence.

| Event | Required state-machine action |
|---|---|
| Advance proposed | Verify full backing and control of the resource advanced. Reserve the debtor’s specified fallback for the full fixed obligation in the appropriate capacity and time window. Prevent competing reservations against the same quantity. If either resource is unavailable, keep the proposal waiting. |
| Primary work delivered | Independently verify the quantity and quality, identify the receipt uniquely, and credit it once. Release fallback capacity beyond what the unpaid balance requires, allowing for the evidenced delivery rate. |
| Debtor reports inability, or the delivery window closes | Apply all verified performance first. Activate the preauthorized substitute for the confirmed shortfall. An unanswered message by itself is insufficient evidence that performance failed. When records disagree or a partition obscures them, keep the disputed quantity pending and process the undisputed quantity. |
| Substitute use produces value | Credit the originator with the accepted use or output specified in advance. Reduce the outstanding claim by exactly that amount. A reservation and its later delivery cannot both retire the same units. Replaying a receipt has no additional effect. |
| Balance reaches zero | End access, release any surplus reservation to the debtor, and retain evidence sufficient to reproduce the calculation. Later use or production belongs to the resource owner. |
| All pledged alternatives are physically unavailable | Leave the uncovered quantity outstanding at its existing amount and await eligible replacement capacity. The protocol has no authority over other assets or compulsory personal labor. Ordinary settlement requires no lawyers, courts or external collection. |

**Example of an unavailable time commitment.** Suppose the debtor owes eight hours of a defined grain-cleaning service, measured as **800 kg accepted at a specified grade**. A member-run facility can operate the debtor’s pledged sorter even if the debtor is absent. For illustration, the sorter normally delivers **200 accepted kg/hour** and the reserve is sized at a conservative **160 kg/hour**, based on comparable runs. Five machine-hours are reserved up front. If the debtor completes five hours and delivers 500 accepted kg, **300 kg remain**. The scheduler books **90 minutes** of sorter time at the normal rate and holds another **22½ minutes** as a buffer. If the run delivers only 240 accepted kg, the remaining **60 kg** can be met from the buffer at 160 kg/hour. Release any unused time on completion. The system activates only reserved or newly authorized capacity, credits only actual accepted output and adds no charge for delay. An unearned share of future production is never included in the shortfall.

### Reproducible calculation

This Python example calculates the allocation and the two booking durations using exact arithmetic. Its inputs represent independently verified records. Reservation, authorization and receipt checks belong to the state machine above.

```python
from fractions import Fraction


def two_member_shares(originator_only, growers_only, combined):
    if not (0 <= originator_only <= combined and 0 <= growers_only <= combined):
        raise ValueError("Review the evidence before allocating this output.")
    originator = Fraction(originator_only + combined - growers_only, 2)
    return originator, combined - originator


def booking_minutes(remaining_kg, accepted_kg_per_hour):
    if remaining_kg < 0 or accepted_kg_per_hour <= 0:
        raise ValueError("Check the outstanding quantity and the delivery rate.")
    return Fraction(60 * remaining_kg, accepted_kg_per_hour)


assert two_member_shares(40, 20, 100) == (60, 40)
assert two_member_shares(0, 0, 0) == (0, 0)
assert booking_minutes(800, 160) == 300
remaining = 800 - 500
scheduled = booking_minutes(remaining, 200)
buffer = booking_minutes(remaining, 160) - scheduled
assert scheduled == 90 and buffer == Fraction(45, 2)
assert booking_minutes(remaining - 240, 160) == buffer
```

## Independent acceptance tests

- Offer the same asset or capacity interval to two loans concurrently. Total confirmed allocations must stay within verified availability, including during recovery from an interrupted reservation.
- Move the clock forward while holding every contribution constant. The debt and the originator’s gain must be identical before and after.
- Replay an accepted receipt and then present conflicting quantities under the same receipt identifier. The first replay has no effect and the conflict is recorded for independent review.
- Verify that the worked case allocates 60 kg and 40 kg out of exactly 100 kg, that the eight-hour obligation produces a 90-minute substitute booking after 500 kg is delivered, and that only 240 kg of substitute output leaves 60 kg outstanding.
- Confirm that settlement ends resource access, that a failed project creates no output-share debt, and that the transaction can complete on member-operated devices with external payment services absent.

Record forecast and actual output, time to settlement, resource use and each participant’s benefit. A successor model can improve production estimates on new projects. Previously recorded obligations and the fixed allocation rule for an active transaction keep their original version.
