# Rebooking, and a schedule that behaves like a real day

Item 20 of the stage 1 plan (closure rebooking), plus the rest of what makes the demo offices behave like a real
office, so the demo and the pilot run the same rules on the same kind of data.

## Rebooking: a closure or a provider out

`agents/rebooking.py`, `POST /offices/{id}/rebook`, `make rebook o=<office> date=<day> provider=<id>` (no provider:
the whole office is closed).

- Every visit that day (that provider's, or everyone's) is cancelled, including visits the agents booked by text
- Each patient gets a text with the next two times from the day after: "We're sorry: we have to move your visit on
  Tuesday (your provider is out that day). Reply 1 for ... or 2 for ...". The reply books it like any other
- Patients texts cannot reach, or with nothing open to offer, go to the front desk as calls
- The day is recorded as out (`provider_out`): the plan, booking by text and the scheduler book nothing more with
  that provider that day. The freed time is not offered to backups: nobody can use it
- A service message, not outreach: no holdout, not held to the weekly cap; opt-outs and consent still apply, and
  after STOP it may go by email, like a visit confirmation

In the simulated pilot, a provider calls out for tomorrow about 4 days a year, and the office has Sadhana move
their visits; patients pick a new time as they would.

## What else the simulator now does, and the product uses

Holiday hours follow what dental office sources report: most close the six major holidays, many keep shortened
hours on Christmas Eve and New Year's Eve, most stay open on Presidents' Day, and the week after Christmas brings
heavy cancellations (one dentist writing for the AGD saw production fall over 80% that week). No survey gives
percentages, so each office sets its own in its settings.

| In a real office | Simulator | Product |
|---|---|---|
| Unplanned sick days | each clinician misses about 4 working days a year; that day's visits are cancelled that morning and most rebooked | rebooking, above |
| Visits run long or short | each provider runs a little long or short on average, each visit varies about 12% | exam routing plans with each provider's measured drift (median check-out past the booked end, last 90 days) |
| Late arrivals | patients arrive a minute late on average, later the less punctual they are; a late start pushes the end out | the huddle flags patients who are usually 10+ minutes late |
| A front desk with limited time | the desk gets through about 30 calls and follow-ups per person on shift, oldest first; the rest wait | day-before reminder calls are capped by what the desk can do, highest risk first; the huddle shows the desk's load |
| A reminder call works | a day-before call brings in some patients who would have missed (the confirmation effect for a call) | measured against the holdout like the texts |
| Holidays | closed on the days most dental offices close (New Year's Day, Memorial Day, July 4, Labor Day, Thanksgiving, Christmas Day) and the observed weekday when one falls on a weekend; half days (closing at 1pm) on Christmas Eve and New Year's Eve; open on Presidents' Day, MLK Day, Columbus Day, Veterans Day, Juneteenth and Good Friday unless the office closes. The Queens demo also closes for Lunar New Year and has a half day after Thanksgiving; the Manhattan demo closes the day after Thanksgiving | the same calendar everywhere; in the pilot the office's closed days and short days come from its practice software. The week between Christmas and New Year's stays open, with the extra cancellations and no-shows offices report |
| Rooms and assistants | as before: each provider has a room (the demo offices have enough), procedures always have an assistant | not modeled; the demo offices are never short of either |

Check-in and check-out times come from the practice software where it records them (most do); where it does not,
exam routing falls back to 5 minutes past the booked end for a doctor, and nobody is flagged as usually late.

Not modeled: school breaks other than summer and the December holidays (mid-winter and spring recess bunch up
children's visits); a pilot office's own data will show it.

The measured lift for confirmations now includes the calls; the simulator's true lift for the scorecard does not
yet count them, which matters only once the confirmation holdout is large enough to be graded.

## What the first full run changed

- Exam routing gives a doctor's visit a step-out window by its booked length (40 minutes or more), not its length
  with the usual overrun added: a 35-minute filling that runs 5 minutes long is still too short to leave
- Family offers can sit side by side in another hygienist's chair as well as back-to-back with the same one. With
  sick days moving visits around, back-to-back alone found almost none in the group office (2 in two weeks on
  main, 0 after), when group offices routinely seat a parent and child at once
- The forecast's weekly error is graded on the weeks nobody was out unplanned. A sick day (or a storm closure) shows
  in the practice software as three or more of one provider's visits cancelled that same morning; no forecast sees
  it coming, and in a two-hygienist office it is 12-15% of the week. The Manhattan demo's misses were exactly those
  weeks (35 hours against the usual 42-46, with the week fully booked). The quarter total still counts every week,
  and the scorecard reports the all-weeks error alongside
- The outreach test asks whether the measured lift is off by more than chance allows (3.29 standard errors, 99.9%)
  instead of whether the truth falls inside the 95% interval, which misses 1 time in 20 by design. In the group
  pilot the arms were equal on the hidden chance of booking (13.4% held out, 14.0% contacted), every target had one
  result, and no target was counted twice; the holdout simply came in low (7.6% against 13.4%), 3.15 standard errors
  out. The product still reports the 95% interval
