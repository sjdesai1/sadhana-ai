# Weekly owner digest

Item 12 of the stage 1 plan. `make digest` writes one page per office for the week ending Sunday
(`outputs/digest/<office>/<date>.html`) and the postcard list next to it (`<date>_postcards.csv`);
`GET /offices/{id}/digest?end=YYYY-MM-DD` returns the same. For the owner only; nothing on it is sent to patients.
Settings: `digest` in `configs/practice.json`.

The week ends on the last Sunday, so it goes out Monday morning. A simulated office uses the first Sunday after
its fixed today: the pilot's first week (`make digest end=2026-11-15` for another).

## To act on

Up to six lines, most pressing first, each only past its threshold: missed visits over the 10% target, four or
more hygiene hours open next week (with the emptiest day), under 80% of cleaning patients leaving with the next
visit booked, $1,000 or more of treatment accepted in the last year by active patients with no visit, insurance claims waiting over 60 days, perio
maintenance under 80% on schedule, the postcard list, open front desk tasks, opt-outs over 2% of messages.
A quiet week says nothing needs attention.

## The office's week

From the practice software, against the four weeks before: production (fees of the codes on completed visits,
measured like the huddle), collections (payments received), visits due and missed, new patients, and cleaning
patients who left with their next visit booked (pre-booking). This is the latest week the practice software has
results for, so a late sync shows an older week rather than an empty one.

## Practice health

- Production pace: the month so far, what is booked for the rest of it (times the office's show rate), and last
  month
- New patient retention: patients first seen 6 to 12 months ago who came back or have a visit booked
- Insurance claims waiting, by days since submitted: 0-30, 31-60, 61-90, 90+
- Perio maintenance on schedule: seen for perio within 4 months, or booked
- Postcards: active patients over 6 months since a cleaning, with nothing booked, whom texts cannot reach (no
  text consent, no cell phone, or opted out of texts; a child's contact is the guardian). A care reminder by
  mail; the office prints names and addresses from its practice software by patient ID. Opting out of texts is
  not opting out of mail; patients flagged do-not-contact in the practice software are left off when printing

## Sadhana's week

Messages, replies, visits booked by text (and their scheduled value), cancelled slots refilled, opt-outs, front
desk tasks. Booked by text is activity, not value recovered: the monthly report counts only what beats the
holdout group.

## Next week

Booked hours against chair time for each column (the agents' bookings included, cancellations taken out), open
hygiene hours and the emptiest day, production booked.
