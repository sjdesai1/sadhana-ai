# Reminders by risk

Item 17 of the stage 1 plan. More reminders for visits likely to be missed, fewer for reliable patients. Settings:
`configs/reminders.json`. Code: `optimizer/reminders.py` (the plan), the outreach agent (texts and calls).

## Tiers

Every booked visit in the plan's two weeks gets a tier from its missed-visit score, against the office's own
average (a fixed cut-off flags almost nobody where missed visits are rare, and almost everybody where they are
common):

| Tier | Score | What happens |
|---|---|---|
| Reliable | under 0.6 times the average | the office's own reminder only |
| Usual | in between | one confirmation text two days before |
| Likely to miss | 1.5 times the average or more (and at least 5%) | a text three days before, and a front desk call the day before if there is no reply |

Why fewer for reliable patients: an extra text barely changes whether they come, and it uses up their weekly
message cap (two a week), which the outreach for overdue cleanings and open treatment could use.

## Rules

- Texts and calls land on send days only (Monday to Saturday), moved earlier when needed; nothing is sent the day
  of the visit or after it
- The confirmation is the same holdout-measured message as before ("reply C to confirm or R to reschedule"), so the
  lift for confirmations is measured against the holdout group. Patients in the holdout get no text and no call
- The day-before call is skipped when the patient confirmed by text or the visit was cancelled
- `make optimize` prints the tiers; the scorecard checks that no reliable visit got a confirmation text
  (`outreach.reminders_to_reliable`) and no holdout patient got a reminder call
  (`outreach.reminder_calls_to_holdout`)

The simulator credits the confirmation text, not yet the extra call, so the measured lift for confirmations
understates what the calls add.
