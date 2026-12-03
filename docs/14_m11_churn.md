# Churn and lifetime value

Item 3 of the stage 1 plan: find active patients likely to stop coming before they are overdue, rank them by what
the office stands to lose, and grade both against the simulator's hidden record of who actually left.

## The churn model

- Who: active patients, meaning a completed visit in the 18 months before the day scored
- Label: no completed visit in the next 12 months (what the office would call losing a patient)
- Training: monthly snapshots from the office's second year on, so each patient appears many times at different
  points in their history; tested on the latest three snapshots whose year is over, never seen in training;
  recalibrated on the months before the test (guarded, as for the other models)
- Features: visit history (visits, misses, cancels, days since the last visit, tenure), whether a next visit is
  booked, open and declined treatment, household (how many others, how many still active), payer type, age,
  contact on file. Never language, zip, neighborhood or sex (checked by the scorecard)

Results on the demo offices (2026-11-01): solo AUC 0.85, calibration error 0.03, 37% of active patients with no
visit in the next year; group AUC 0.84, calibration error 0.03, 44%. Whether a next visit is booked matters
most, then time since the last visit and recent misses.

The base rates look high next to the usual "10-20% of patients lost a year": that figure counts patients who
leave for good, while "no visit in a year" also counts patients who drift and come back later. Both are real
lost production; the report says "no visit in the next year", not "leaving".

## Lifetime value

`patient_value` (one row per active patient, rebuilt nightly with the models):
- Annual value: what the office collected from the patient over the last two years, per year, times the office's
  margin share (margin over collected across its procedures and payers)
- Lifetime value: three years of annual value, each year weighted by the chance they are still a patient
  (1 - churn risk)^year, discounted 10% a year
- Value at risk: churn risk x lifetime value

The front desk and the dentist get the list ranked by value at risk (`GET /offices/{id}/patients-at-risk`) to
reach personally. No patient sees a score.

## In the monthly report

"Patients likely to leave": how many active patients have at least an even chance of no visit in the next year,
the margin they bring in a year, expected margin at risk across all active patients, and the value on the desk's
call list (the 50 with the most at stake). Settings in `configs/reports.json`.

Demo offices: solo 403 of 1,497 active patients high risk; group 2,022 of 4,173.

## Graded against the hidden record

The simulator records when each patient left (moved, switched dentist, insurance change, unhappy, deceased) or
quietly stopped booking. The scorecard scores the test snapshots and checks how well the churn score ranks the
patients who were really gone a year later, including those who had already left without telling the office.

Scorecard checks: churn AUC 0.70 or more, calibration error 0.06 or less, AUC against the hidden record 0.65 or
more. All nine scorecard runs pass, including the three hidden test offices: AUC 0.83-0.85, 0.72-0.78 against
the hidden record.

A tried and dropped change: having departing patients stop booking at checkout months before they leave (a real
early sign). It made departures easier to see, but it shifted the simulator's other benchmarks and the
missed-visit model; the simulator stays as tuned (docs/12_benchmarks.md), and the model passes without it.
