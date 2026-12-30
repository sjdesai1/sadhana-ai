# Demo mode

The whole product, start to finish, on a demo office, in a form to show a dentist.

## Part 1: one command and a start page

`make demo` (or `make demo o=solo_small_uws` for one office) runs, for each demo office, the same modules as the
make targets in the order a pilot office goes through them:

1. Simulate the office's history (`make sim`, seed 42)
2. Load it the way the practice software sync would (`make sync`)
3. The office's market from public sources (`make market`): the answers downloaded last time when there are any,
   otherwise a fresh download; if the sources cannot be reached the demo goes on without it
4. Train and score the models (`make models`)
5. Plan the next two weeks (`make optimize`)
6. A month of outreach with a holdout group (`make outreach`)
7. The morning huddle sheet (`make huddle`)
8. The weekly owner digest (`make digest`)
9. The monthly report and the return on the fee (`make report`)

A step that fails stops that office's run (each step reads what the one before wrote) and `make demo` exits with
an error. Then it writes:

- `outputs/demo/<office>/index.html`: the office's start page. The report's headline on top (recovered at least,
  the most likely figure and its range, the return on the fee at least), links to the newest report, huddle sheet
  and digest, and each step's result. A page that was not made shows as not made, never as a dead link
- `outputs/demo/index.html`: every demo office with a start page

## A headline a dentist can believe

The first run on the small office said $52,572 recovered in about three weeks, against $50,329 the office
collected in October. Two things made it too high:

- A lucky draw. Treatment follow-up measured a 13.2% lift against a true 5.6% (99 patients held back); recall
  measured 11.2% against a true 17.4% (50 held back). At the true lifts the month was about $32,600
- Bookings only moved earlier counted as new money. The comparison looked at bookings within 14 days of the
  message, so a patient who would have booked in week six anyway counted as recovered when a text got them to book
  in week one. The simulator had no bookings after the 14 days, so its own truth carried the same inflation; in a
  real office the holdout catches up and the report would overstate every month

The fixes:

- The simulator follows each patient for 90 days (`configs/simulator/responses.json`: `window_days` 90,
  confirmations stay at 14). The natural chance of booking is for those 90 days (about 40% of overdue patients and
  16% of open treatment book on their own; assumptions until the pilot's holdout groups measure them), and outreach
  moves a share of the patients who would not have booked within them. A booking only moved earlier is part of the
  natural chance, so it is not counted. Patients who would have booked anyway still reply yes and book by text
  sooner: that shows in booked by text, not in recovered
- The report leads with "at least": the one-sided 95% low end of the total, each source's standard error combined
  in quadrature (sources are measured on separate groups). The most likely figure and the range follow it. One
  lucky month can no longer double the headline
- The scorecard grades it: `report.at_least_vs_true`, the headline over what outreach really added (each source's
  true lift in the report's own terms). A one-sided 95% low end sits above the truth about 1 run in 20 by design,
  so a check on each run failed on that 1 in 20 (the payer-cut run, 1.13, after the planner's lifts changed which
  draws each run got). It is graded across runs instead: no more runs above the truth than a 1-in-20 chance gives
  99% of the time (3 of 16). A run above that means the ranges are too narrow

Seen on the scorecard (December 2026): on its own measurement, an office's headline was $0 in 10 of 16 runs and
above the truth in 3 (by 5%, 5% and 13%). Pooled across the runs it was 72% to 96% of the truth in every one: the
measurement a pilot office gets once others join

## One lift across offices

With both fixes the small office's report read "at least $0", most likely $22,261. Honest, and true of any office
this size: one month held back 98 treatment patients (lift 4.1%, 95% range -9.2% to 16.4%), 50 recall patients and
3 confirmations, too few to prove much at 95% on its own.

The lift is now measured across offices together, the way a trial run at many sites is combined:

- `lift.pooled`: the fixed-effect (inverse-variance) average of each office's latest lift, weighted by how
  precisely each office measured it, so an office with 3 people held back barely counts
- The report applies the pooled lift to the office's own patients: its own people reached, its own share who would
  not have booked anyway (its holdout rate), its own visit values. A note gives the pooled lift, how many offices and
  people it rests on, and what the office measured alone
- Offices pool when they share a `lift_pool` in their settings: the three demo offices share "demo"; the pilot
  offices will share one too. Only counts and rates cross between offices, never a patient; the BAA's data-use terms
  should still cover it
- `make demo` runs every office through outreach first, then the reports, so each report pools this run's
  measurements. One office alone (`o=solo_small_uws`) pools with the other demo offices' last measurements
- Scorecard runs stay apart (each run's own report is graded on its own measurement). After the last run,
  `report.pooled_at_least_vs_true` grades every run's report with the lift pooled across all of them against that
  office's own truth: pooling must not overstate an office whose patients answer outreach less than the others'

Pooling does not help the first pilot office while it is the only one; its report shows its own wide range until
others join. A running total since the start, which narrows month by month, is on the pilot readiness list.

## Why it reuses the make targets

Demo and pilot should work the same way. The demo adds no numbers and no code path of its own: it runs the
product's commands and links the pages they write. What a dentist sees in the demo is what the pilot office gets,
with simulated history in place of their practice software's.

## Limits

- Each run starts from a fresh simulation, so a run takes a few minutes per office (the scorecard runs the same
  steps for 16 offices in about ten)
- The pages are files on disk; the walkthrough and `make demo-serve` (localhost only) came in part 2
  (docs/41_m38_demo_walkthrough.md)
- The pilot's real holdout results come in over 90 days, so a month's figure firms up three months after it; how
  the report shows a month still in progress is part of pilot readiness
- The small-office known limits (STATUS) apply to the small demo office: its missed-visit ranking and forecast are
  weaker than the larger offices'
