# Care due on the huddle sheet

Care the chart says a patient on the schedule is due for and has not had, for the dentist and hygienist. Never a
message to a patient: the clinician decides at the visit.

## What is flagged (practice/gaps.py, configs/gaps.json)

| Flag | Rule |
| --- | --- |
| Bitewing x-rays | Age 6 or older; none (or full x-rays) within the plan's frequency |
| Full x-rays | Adults; none (or a panoramic) in 5 years |
| Fluoride | Under 16, the middle of the plans' usual age limits (14 to 19) |
| Sealants | Ages 6 to 15; a permanent molar present, no filling or crown, never sealed, nothing open on the chart |
| Gum disease | Charted stage 2 or worse, not on maintenance, no deep cleaning in 2 years and none proposed: for the dentist to diagnose |
| Arestin | Maintenance patients charted stage 3 or 4 who still bleed |
| Desensitizing | Sensitivity on the chart |
| Present again | Treatment declined 6 months or more ago, the largest 3 |

- Frequencies come from the procedure catalog (the plans' usual limits). An item is due when the plan pays again
  and the last one is at least its share of the period ago ("2 per 12 months": six months)
- Care already booked on the visit is not a gap
- Insured patients see "plan pays again"; cash patients see the fee. The benefits check at check-in still applies
- Left out: adjunctive oral cancer screening (D0431). The ADA's 2017 oral cancer guideline recommended against
  light-based and salivary adjuncts for evaluating lesions, and an extra charge on patients with nothing suspicious
  is not clinically appropriate care. Revisit after reading the guideline's 2026 update

## Measured like outreach

Each item on a patient seen during the outreach month is a target: flagged on the huddle sheet, or held back (no
flag, same 20% share as outreach) so the report can measure what the flags add. Items are held back one by one, not
whole patients: items differ a lot in how often they are done anyway (bitewings at most visits, an undiagnosed deep
cleaning rarely), and holding back whole patients put a few patients' mix of items on each side. A first version
did that, and the small office's measured lift missed the truth by more than its interval allowed. The dentist still examines held-back
patients as usual. The outcome is whether the item is done at the visit (or booked, for declined work).

The report adds two sources, "Care due, flagged on the huddle sheet" and "Declined treatment presented again",
valued at each item's own collected value. The scorecard grades the care-due lift against the hidden truth like
recall and treatment (`outreach.care_due_lift_error_in_se`).

## The simulator

A busy office does not do every due item. `configs/simulator/clock.json` `visits.preventive_skip`: bitewings
skipped at 20% of due visits, full x-rays 25%, children's fluoride 30%. In the charts, 30% of untreated gum disease
at stage 2 or worse has no deep cleaning proposed, and 12% of adults with gum disease or grinding have sensitivity.
The skips come from their own random stream, and the chart gaps are applied after the history (proposed deep
cleanings never acted on are taken off, as if never charted), so every other draw in the simulation stays where it
was. A first version drew them inside the charts, which reshuffled the whole history and moved unrelated tests (the
solo office's quarter forecast, a double booking). Care-due outcomes in the outreach month also draw from their own
stream, so outreach results are unchanged. Assumptions until a pilot office's history shows its own rates.

When flagged, the chance the item is done at the visit anyway is the office's own diligence (`clinical.done_anyway`
in `configs/simulator/responses.json`: 80% for bitewings, 10% for gum disease the office has not diagnosed), and the
flag moves about 10% of the rest. Reminders to clinicians move care by about 4 to 7 points in trials (Cochrane:
Shojania 2009, on-screen reminders, median 4.2 points; Arditi 2017, printed reminders, median 7 points).

## Limits

- The gum disease flag rests on the office's charting. Offices that chart pockets unevenly will see fewer flags,
  or wrong ones
- Plans differ on fluoride age limits and frequencies; the catalog holds the usual ones, not each plan's
- Each item is small ($65 to $340), so the dollars per month are modest. The value is in how often it comes up
- A small office sees few flagged items in a month (57 at the small demo office, 4 held back), too few to measure on
  its own: its report uses the lift pooled across offices, and the scorecard grades lift accuracy only where 30 or
  more were held back (`LIFT_GRADE_MIN_HOLDOUT`)

First scorecard (December 2026), per month: care due $233 to $1,589, declined treatment presented again $1,706 to
$6,553. The care-due lift error failed at two small study offices with a handful held back, which is what the floor
of 30 is for, and at the reliable small office with more than 30, which is why items are now held back one by one
