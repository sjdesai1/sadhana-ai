# Lab work, balances, referrals, and no repeated texts

Step 4 of the v1 revenue items, part 2b.

## Lab work back with no visit booked

- Any catalog item made by a lab (crowns, implant crowns, veneers, night guards, retainers, aligners, take-home
  whitening trays). The office usually cannot bill until the work is placed, so a case back from the lab with no
  visit booked is money waiting
- New synced table `lab_cases`: sent, due, back, placed (Open Dental keeps lab cases; read by the sync at the pilot)
- Outreach (lift group `lab_ready`, `configs/lab_cases.json`): from the second day after the case came back, one text
  per case: "Your dental work is back from the lab and ready to be placed. Reply YES and we'll find a time." No
  procedure named. A YES offers times for that item. Its own holdout; first in the day's order after confirmations
  and slot offers. Placing accepted work is never treated as a cosmetic offer, even for veneers or aligners
- Huddle: a line when the patient is already on the day's schedule ("place it today if there is time, or book the
  visit before they leave")
- Digest: the count and value of lab cases back with no visit booked
- Report: "Lab work placed after a ready text", valued as the item itself
- Simulator (`configs/simulator/records.json`): every placed lab item has a case sent before the placing visit; 60% of
  booked lab work has its case out or back; 15% of accepted lab work with no visit booked has its case back and
  waiting. Without a text, 0.45 x (0.5 + trust) book on their own or after the desk's call (at most 0.85); the text
  moves 30% of the rest (before responsiveness and trust). Assumptions until the pilot's own lab records

## Balance reminders

- Who (`configs/balance_reminders.json`): the family's own balance (what insurance still owes is left out) of at
  least $50, partly over 30 days old, never on a payment plan; largest first, at most one reminder per guarantor
  every 90 days
- One plain text to the guarantor: "There is a balance on your account with us. Reply or call the office and we'll
  help you settle it or set up a payment plan." No amount (the front desk confirms it) and no payment link. A reply
  goes to the desk
- Its own holdout (lift group `balance`), measured on whether the balance is paid within 60 days. Report: "Balances
  paid after a reminder", valued at the family's own balance; cash in, no chair time
- Simulator: 0.35 x (1.3 - price sensitivity) pay within 60 days with no reminder; the reminder moves 15% of the rest

## Referral asks and who referred each patient

- New synced table `referrals`: how each patient found the office (referral, insurance directory, web search, ad,
  promotion, walk-in, unknown) and who referred them. The practice software's referral source at the pilot; the
  report's new-patient section shows the share referred by a patient. Step 5 breaks new patients down by source
- The ask rides on the review request: for established patients (at least 3 visits kept) whose contact agreed to hear
  from the office beyond care, the review text adds "If you know anyone looking for a dentist, they can mention your
  name when they call." One text, not two. On its own (kind `referral`) only when the review went out more than 90
  days ago, at most once a year per contact
- No incentive, ever: referral rewards raise fee-splitting and Medicaid anti-kickback questions. Nobody is phoned
- Not measured with a holdout: new patients come from outside the patient list. The pilot compares referred new
  patients before and after

## The same text never twice in a week

From an optometrist's office: the same "ready for pickup" text arrived twice in one day. Sadhana now holds back a
message whose exact words already went to that contact in the last 7 days (`messaging.json` `duplicate_days`): the
target is marked blocked with the reason. Two children's identical reminders to one parent get one text. Graded on
every scorecard run (`duplicate_within_week` in rule violations), with referral asks without consent.

## Benefits are labeled as estimates

Benefits left come from the plan's maximum less this office's own claims: care at another office and plan changes
are missed. The dentist's notes, the next-best reasons, the optimizer summary and the report now say "estimated".
Patient texts never carry an amount. v2's eligibility check replaces the estimate where the insurer returns the
remaining maximum (STATUS, pilot readiness).
