# New patients and the outreach funnel

Step 4 of the v1 revenue items, part 2a. New patients who never came back get one follow-up. The report shows where
each kind of outreach gains and loses people, and how new patients do.

## New patients who never came back

- Who: a kept new-patient visit 60 to 180 days ago, no visit kept since, nothing booked, never anyone the office
  archived (`sadhana.data.queries.not_back`, `configs/new_return.json`). Before 60 days most have no reason to come
  back yet; after 180 days the six-month cleaning reminder takes over
- New patients are found by the practice software's new-patient visit type, so a regular patient with a long gap is
  never counted as new
- One plain text each, held out or not: "Thanks again for choosing us for your first visit. We'd like to see you
  back: reply YES and we'll find a time for your next visit." A "Yes" offers times like recall
- Its own held-back group (lift group `new_return`), last in the day's order after win-back, at most 20 a day.
  Counted on the report as "New patients back for a second visit", valued as a cleaning visit, like recall
- Patients with diagnosed work are usually reached first by treatment follow-up, which comes earlier in the order

## The funnel

For each kind of outreach (cleaning due, treatment, win-back, new patients, confirmations), of the patients
messaged: the share who replied (any reply within a week), booked, and came; next to the held-back group's booking
rate, which shows what would have happened anyway. Confirmations have no booking step: their figure is the share
who kept the visit, against the share who kept it with no text.

"Came" is the share of bookings whose visit has happened that were kept. The headline already counts only visits
kept (the extra bookings times the office's kept rate); the funnel shows that rate for outreach bookings on their
own. In production it comes from the sync after each visit date.

## New-patient numbers

On the report, last 12 months:
- First visits kept, of those booked
- Of new patients first seen 6 to 12 months ago, the share who came back for a second visit or have one booked
- The share of work found at the first exam that was accepted, next to every patient's (cosmetic left out)
- New patients seen 2 to 6 months ago who have not come back: the list the follow-up works from

## In the simulator

- A new patient who has not come back books on their own within 90 days at 0.35 times their recall compliance, a
  little over half a recall patient's chance; the follow-up moves 12% of the rest (before responsiveness, trust and
  channel). Patients who really left (moved, switched dentists) never come back. Assumptions until the pilot's
  held-back group measures them
- Whether a booking is kept: the patient's own no-show rate plus half their late-cancel rate (the other half rebook
  and come within the window)
- Both draw from their own random streams, so every earlier outreach result stays as it was

Not built: calls and website inquiries that turned into bookings. That needs phone and web data: v2, with missed-call
text-back.

## Grading lifts on the truth's spread

The scorecard grades each measured lift by its distance from the truth in standard errors. That standard error now
comes from the simulator's true chances for each target (`responses.lift_sd`), not from the run's own interval. Found
when win-back at the group office failed at 3.5 standard errors: none of the 114 held back came back, against 3
expected (about 1 time in 20), while the messaged group drew high (59 against 43 expected). With no successes in the
holdout, the run's own interval looks nearly certain about a rate that is really 2.6%. On the truth's spread the same
miss is about 3.0 standard errors. The arms were checked: what each would have done anyway was close (2.6% against
3.0%), so the comparison was fair. The product's intervals for offices are unchanged, and whether each interval covers
the truth is still reported.
