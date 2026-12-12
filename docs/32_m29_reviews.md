# Review requests

Item 22 of the stage 1 plan, the last of v1. After a completed visit, one text (or email) asks the patient for a
Google review. Code: `agents/outreach.py` (`_review_requests`), replies in `agents/replies.py`. Settings:
`configs/reviews.json`; each office's review link is `review_url` in its config.

## The rules

- Everyone is asked. No score, survey, mood, balance or reply decides who gets a request. Asking only the patients
  likely to be happy (review gating) is against Google's review policy and the FTC's rule on consumer reviews, and
  it makes the office's rating a lie
- No incentive, ever: no discount, gift, raffle or credit for a review
- Once a year per contact at most. A guardian with two children seen is asked once
- Sent on the first send day after the visit, within a week of it, when the patient has no other message that
  day: care messages go first, and the usual caps, quiet hours, consent and opt-outs apply.
  Never a phone call
- The text: "Thank you for visiting {office}. If you have a minute, a Google review helps others find us: {link}"
  (Spanish too). It says nothing about the visit or the care
- A reply to a review request goes to the front desk for a person to read; no automatic answer, and a "Yes" never
  books anything
- The office never answers a public review in a way that confirms someone is a patient. The product drafts no
  public replies; any later reply drafting has to keep to that (HHS has fined dental practices for answering online
  reviews with patient details)

## In the simulator

- A few patients opt out after a request (the usual opt-out rate per message) and about 3% text back a thank-you,
  which goes to the desk. Whether they post a review happens on Google and is not simulated

## Scorecard checks

- `reviews.reachable_asked_share` at least 90%: of the patients seen on the office's last two open days before the
  pilot (so their whole week to be asked falls in it) whom the office
  can text or email and who did not opt out, nearly all are asked (the rest only when caps filled the whole week);
  a gating rule would fail it. With a three-day window, two scenarios with extra confirmation texts lost 13% and
  20% of patients to caps, so the window is a week
- `reviews.asked_twice_in_a_year` 0
- Offices without a review link (the hidden offices' configs have none and are not edited) report n/a

## Limits

- Review requests count as informational messages to the office's own patients and go only where consent is on
  file; review with counsel before launch
- The product cannot see whether a review was posted, so it reports requests sent, not reviews gained
