# Reminders by risk

Item 17 of the stage 1 plan. More reminders for visits likely to be missed, fewer for reliable patients. Settings:
`configs/reminders.json`. Code: `optimizer/reminders.py` (the plan), the outreach agent (texts and calls).

## Tiers

Every booked visit in the plan's two weeks gets a tier from where its missed-visit score ranks among the office's
booked visits. Ranking, not cut-offs against the average: the missed-visit model separates patients only weakly, so
its scores bunch near the average and an average-based cut-off put almost everyone in the middle (16 of 281 visits
rated reliable at the group office on the first run). The ranking still separates them.

| Tier | Rank | What happens |
|---|---|---|
| Reliable | the lowest 30% | the office's own reminder only |
| Usual | in between | one confirmation text two days before |
| Likely to miss | the top 10% (and at least a 5% chance) | a text three days before, and a front desk call the day before if there is no reply |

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

## No reply: the signal that matters most in real offices

A patient who has not answered the confirmation text by the day before is more likely to miss. How much more is
measured on the office's own confirmations (`agents/reply_signal.py`): the missed-visit rate of texted visits with
no reply, over the rate of all texted visits, once their outcomes are known. Until 100 outcomes are known it leans
on an assumed ratio of 2 (about twice as likely to miss), shrunk toward the measured one as they come in.

- The day before, every texted visit with no reply has its chance raised by that ratio. A usual visit that reaches
  the likely-to-miss tier gets the desk call too, not only the visits that started there
- The huddle uses the raised chance for its at-risk flag and says why ("no reply to the reminder")
- The scorecard reports the ratio and whether it is measured or still assumed

The demo and the pilot work the same way. The simulator's patients reply C only when they mean to come, except
that 1 in 5 of those who end up missing confirm anyway, so a missing reply carries real risk without being a sure
sign. In a real office the ratio is measured from day one and replaces the assumption within a few weeks.

The simulator credits the confirmation text, not yet the extra call, so the measured lift for confirmations
understates what the calls add.
