# Morning huddle sheet and front desk alerts

Item 11 of the stage 1 plan. `make huddle` writes a one-page sheet for the next day with visits booked
(`outputs/huddle/<office>/<date>.html`, printable); `GET /offices/{id}/huddle?day=YYYY-MM-DD` returns the same.
For the office team only; nothing on it is sent to patients. Settings: `huddle` in `configs/practice.json`.

## Each booked visit, with what it needs

- At risk of missing: missed-visit chance at least 1.5 times the office's average (and at least 5%), so confirm
  by phone. Relative to the office, since a fixed cut-off flags almost nobody where missed visits are rare
- Balance to collect: the family's own balance of $25 or more (not what insurance still owes), at check-in
- Insurance to re-check: the first three weeks of January (new plan year), no benefits on file for this year,
  this year's benefits used up (the patient pays), or the payer on file differs from the benefits on file
- Treatment to discuss: diagnosed work not booked, with codes and value, for the dentist
- Likely to leave: churn risk of 60% or more, so book the next visit before they go
- Family due: others in the household due for a cleaning with nothing booked, to offer times together

## The day at a glance

Scheduled production against the office's usual day, both measured the same way: the fees of the codes on the
day's visits (the usual day averages the last 90 days of completed visits). Then counts of each flag.

## Left without a next visit

Patients seen on the last working day who left with nothing booked, though due for their next cleaning or with
diagnosed work open: the desk's call list for the morning.
