# Same-day treatment

Item 14 of the stage 1 plan. Patients already coming in, with diagnosed work not booked, are offered open time
next to that visit: one trip instead of two. Settings: `configs/same_day.json`. Code: `optimizer/same_day.py`.

## What gets offered

- Patients with a booked visit in the plan's two weeks and diagnosed work still open (proposed or accepted)
- Urgent or needed work only: never elective, never cosmetic
- A crown or implant crown waits while its root canal or implant is still open
- One item per patient, the one worth most (chance of a yes times the chance they come times the margin)
- With a provider who can do it (scope of practice, as for every offer), the visit's own provider first
- Right after the visit, within a 20-minute wait, or right before it, on the same day
- Placed before the rest of the plan, like family offers: the patient is certain to be in the building

The chance of a yes is the item's acceptance score plus an assumed 25% of the rest for the convenience (`lift`),
to be replaced by measured slot-offer results as they come in.

## How it reaches the patient and the desk

- The slot plan carries it (`same_day:<visit>` reason), so the text, booking by reply and the holdout work as
  for any other slot
- The text adds one line: the time is next to their visit, so the care the dentist recommended can be done in
  the same trip. It never names the procedure or a price
- The huddle sheet finds the day's openings live, from the schedule as it stands (the plan starts two days out
  and is rebuilt nightly, so it no longer covers the huddle's day), and flags the visit with the open time and
  the code, so the desk can offer it at check-in
- `make optimize` reports how many offers are same-day

The double-booking rule stays: no provider is booked twice, and a patient already on the books gets no other
offer, except time next to their own visit.
