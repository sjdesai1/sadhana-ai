# Emergency and new-patient holds

Item 16 of the stage 1 plan. Open time kept back for the calls that come in at short notice, released the day
before. Settings: `configs/holds.json`. Code: `optimizer/holds.py`.

## Why

A patient with a toothache wants to be seen today or tomorrow; a new patient wants a first visit this week. An
office that has filled every hour with recall and treatment offers sends both elsewhere, and a new patient turned
away rarely comes back. Filling the schedule should not cost the office the calls worth the most.

## How much to keep back

From the office's own last 26 weeks:

- Short-notice demand: emergencies booked within a day of the visit, new patients within two weeks (they ask for a
  first visit within days and take the first opening); cancellations made before the day do not count
- Holds: the 60th percentile of a week's demand (most weeks are covered, without holding time that goes unused
  week after week), spread over the weekdays those calls come in on, at most 2 of each kind a day. Weeks rather
  than days: one day at a time, a smaller office's typical day has no such call, which would hold nothing
- Each hold is as long as the typical such visit (at least 30 minutes for an emergency, 60 for a new patient), in
  the column those visits use (emergencies with a doctor, new patients in hygiene), near the time they usually
  start, and never more than half the day's open time in that column

## What a hold does

- The plan takes held time out of the open time before anything else, so no slot offer, family offer or same-day
  offer goes there (the scorecard checks: `optimizer.offers_in_holds` must be 0)
- Booking by text skips held time until it is released (`replies.bookings_in_holds` must be 0)
- The day before, a hold is released: the huddle lists it as open for the desk to give anyone, and the live
  same-day check can use it
- `make optimize` reports the holds and their hours

Released holds stay on record until their day has passed, so the huddle can list them after the nightly plan has
moved on.
