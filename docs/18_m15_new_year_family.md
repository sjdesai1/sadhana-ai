# January restart and family scheduling

Items 7 and 8 of the stage 1 plan.

## January restart (item 7)

From December through February each plan run builds `new_year_restart`. Two groups, both with work a dentist
already diagnosed (never cosmetic):
- Maxed out: last year's plan maximum used up (within $100 or 5% of it), with diagnosed work still open
- Put off: declined diagnosed work in the last six months while insured, often waiting for new benefits

In December the list is for the desk to pre-book January. In January and February outreach follows up with them
first among treatment (sharing the treatment daily limit), with one added line: "Your insurance benefits for the
new year have started." It never promises what the new plan pays. These are treatment messages, so the holdout
measures what they add. Settings: `configs/new_year.json`.

## Family scheduling (item 8)

For each cleaning booked in the next two weeks, household members who are due for their own cleaning (six months
since the last one) and have nothing booked are offered open hygiene time right after, or right before, that
visit with the same hygienist, up to two per visit; failing that, side by side in another hygienist's chair
starting within 30 minutes of it (a parent and child seen at once, as group offices book families). Only time the plan has not used, inside office hours, with
turnover, and only cleanings the hygienist is allowed to do.

Offers join the slot plan (`reason` starts with `family:`), so booking, replies and the holdout measurement work
as for any other slot. The chance of booking is an assumption (35%, `configs/family.json`) until slot-offer results
replace it.

Privacy: the text says "It's at the same time as, or right next to, the visit already booked that day, so you can
come in together" only
when it goes to the person who has that visit or is its patient's guardian (a parent for their child). Another
adult in the household gets a plain slot offer; one adult's appointment is never told to another.

## Where it shows

- `make optimize`: how many offers are next to or alongside a household member's cleaning; from December, the
  new-year list (maxed out, put off, value of the diagnosed work) and whether outreach is following up yet
