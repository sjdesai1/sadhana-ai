# Insurance-aware booking

Item 15 of the stage 1 plan. Nothing is offered or booked before the day the patient's insurance pays for it, and
in the last months of the year, work that would run past this year's annual max waits for next year's when that
saves the patient money. Settings: `configs/insurance_booking.json`. Code: `optimizer/insurance.py`, using the
benefits engine.

## Two kinds of wait

- Cleaning frequency: the plan's limit (2 per 12 months; 4 for perio maintenance), from the cleanings the plan
  paid for. A patient whose plan covers the next cleaning only from a later date is not offered a time before it
- Next year's max: in October to December, the benefits engine splits each insured patient's open work. Urgent
  work and work this year's max still covers stay this year; non-urgent work past the max waits for January 1,
  when next year's max covers it. Only when the patient saves at least $50 overall

Cash and Medicaid patients have neither wait here.

## Where it applies

Each wait is a row in `booking_windows` (patient, plan item or blank for a cleaning, first covered day, reason,
what the patient saves), rebuilt with the nightly plan. Every path that offers or books a time checks it:

- The slot plan (open time is valued at zero for a visit before its window), family offers and same-day offers
- The refill agent's freed-slot offers, and the waitlist: moving a visit earlier never lands before its window
- Booking by text: the times offered start on the first covered day

`make optimize` reports how many cleanings are held for coverage and how many items wait for January (and about
how much those patients save). The scorecard checks that no plan offer, refill offer or text booking falls before
its window (`booking.before_insurance` must be 0).

Estimates come from the payer rules on file; the claim decides the final amount. The desk can still book sooner
when the patient prefers: these rules stop the product from doing it on its own.
