# Win-back

Item 21 of the stage 1 plan. Patients with no visit in 18 months or more get a "come back in" message for a
cleaning and checkup, ranked by what they are worth if they return, with their own holdout so the office sees
what the campaign really brings back. Code: `optimizer/win_back.py`, outreach in `agents/outreach.py`. Settings:
`configs/win_back.json`.

## The problem

Most offices carry hundreds or thousands of patients who stopped coming without saying so. Recall outreach covers
patients overdue for a cleaning but still active (seen in the last 18 months). Past that, the office calls them
inactive and usually stops trying, though some only drifted away and would come back if asked.

## How it works

- Who: no visit in 18 months to 5 years and nothing booked (in the practice software or by text since the last
  sync). Patients the office marked as gone (archived: moved, transferred records, asked not to be contacted; or
  deceased) are never on the list. Past five years the number and the relationship are usually gone
- Ranked by value if back: the margin the patient brought in a year while coming in (payments in the two years
  before their last visit, times the office's margin share; at least one cleaning and exam a year at the office's
  fees), over the next three years, each year weighted by a 70% chance a returning patient stays and discounted
  10% a year. Among equals, the more recently gone first
- Rebuilt nightly with the plan (`win_back_list`), with a reason for the desk: "no visit in 23 months; worth about
  $410 a year while coming in; 2 diagnosed items not done"
- Outreach: up to 30 a day after recall, lift group `win_back` with its own 20% holdout, one message per patient
  every six months at most (held out or not). Consent, opt-outs, quiet hours and caps as for all outreach;
  patients with no text or email consent go to the desk as calls
- The message: "Hi, this is {office}. It's been a while since your last visit and we'd love to see you again.
  Reply YES and we'll find a time for a cleaning and checkup." (Spanish too.) No name, no diagnosis, no codes; a
  "Yes" gets the next two openings like recall

## In the simulator

- Patients who really left (moved, switched dentists) without the office knowing cannot be brought back by any
  message: their chance is zero with or without one
- The rest come back on their own rarely in a two-week window (recall compliance x 0.06); a message moves them by
  0.15 before the lapsed-segment factor (0.5), the channel and their responsiveness and trust. Reactivation
  campaigns are generally reported to bring back a few percent of a lapsed list; these are assumptions, graded
  only by the measured lift against the hidden truth

## Scorecard checks

- `outreach.win_back_lift_error_in_se` at most 3: the measured lift matches the hidden truth
- `outreach.win_back_to_archived` 0: never a patient the office marked as gone
- Reported: list size, true and measured lift

## Limits

- A returning patient after years away often needs a comprehensive exam and x-rays, not a periodic exam; the visit
  offered is the office's usual cleaning visit, and the desk adjusts it when they book
- Messaging patients gone 18 months or more: sent as care (a cleaning and checkup reminder to the office's own
  patients) and only with consent on file; review with counsel before launch, as for all outreach
- Value if back uses what they paid before; it does not know why they left
