# Year-end insurance push

Item 6 of the stage 1 plan. Most dental plans reset on December 31, and unused benefits are lost. From October to
December, each plan run (`make optimize`) builds three lists (settings in `configs/year_end.json`).

## Covered cleaning

Insured, active patients with benefits left who can still fit this year's cleaning in before Dec 31:
- fewer than two cleanings this year (adult, child or periodontal maintenance)
- the last one at least six months back by Dec 31, so the plan pays for it
- nothing already booked before the reset

Outreach contacts them first among cleanings due (sharing the daily recall limit), only once the plan would pay
for it within the month. The text is the usual cleaning reminder with one line added: "Your insurance benefits for
this year reset Dec 31." It never says "free": coverage varies by plan. These are recall messages, so the holdout
still measures what they add.

## Notes for the dentist

Booked visits in the next three weeks (to Dec 31) for patients with benefits left and treatment a dentist already
diagnosed but nobody booked. The note sits with the visit on the day's schedule, for example: "$1,200 of
insurance left this year (resets Dec 31); 2 diagnosed items not booked (D2392, D2740), about $1,850". Only
diagnosed work, never cosmetic; the patient hears it from their dentist, not from a sales text.

## Cosmetic for review

Open cosmetic items (whitening, cosmetic orthodontics, veneers) for active patients who agreed to marketing. Paid
out of pocket, since insurance does not cover them, and listed for the dentist to approve before anyone hears
about them. Treatment texts about cosmetic items never carry the insurance line.

## Where it shows

- `year_end_checkups`, `year_end_notes`, `year_end_cosmetic` per office, rebuilt with each plan
- A year-end line in `make optimize` and in the monthly report ("Insurance resetting Dec 31"): patients who can
  still use a covered cleaning, what those visits are worth at the office's fees (a cleaning and exam each), and
  separately the total left unused on their plans, which is far more than one visit uses, how many outreach reached and how many booked, the notes
  and the cosmetic items waiting for review
- Nothing from October to December leaks into the rest of the year: outside those months the lists are empty

Next, item 7 (January restart) picks up the patients who maxed out or put work off until new benefits start.
