# Earlier-time waitlist

Item 9 of the stage 1 plan.

## How it works

- When a reply books a visit more than two weeks out, the confirmation adds: "Want an earlier time? Reply WAIT
  and we'll text you if one opens." Patients can also text WAIT (or EARLIER, ESPERAR) any time they have a visit
  booked
- WAIT puts them on `waitlist` with their next visit (booked in the PMS or by text). No visit found: the desk gets
  a "needs reply" item
- When a visit is cancelled (by the patient, or reported by the PMS), the freed slot goes to the waitlist first:
  patients whose visit is at least two days later, in the same column, that fits the slot and that the provider
  can do. "An earlier time opened on Tuesday Nov 10 at 9:40 AM. Reply YES to move your visit up; the first reply
  gets it." Regular backups fill the rest of the offers
- A yes books the earlier time, cancels the later visit and offers that time in turn, so one cancellation can
  move several people up. The desk gets an FYI for each move
- Once anyone takes a time by text, their other open offers are withdrawn, and a later yes the same day gets
  "You're all set: you already have a time booked" instead of a second booking

Settings: `waitlist` in `configs/messaging.json` (offer WAIT for bookings more than 14 days out; slots at least
2 days earlier). The simulator's hidden behaviour: a quarter of patients booked far out reply WAIT, and 60% of them
take an earlier time when it comes (before text responsiveness).

## Family offers go first

Item 8's back-to-back family offers are now placed before the rest of the plan fills open time, since one trip for
the family is worth more than the same slot to someone else. The rest of the plan fills around them.
