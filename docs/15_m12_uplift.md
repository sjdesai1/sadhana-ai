# Uplift model: who outreach actually moves

Item 4 of the stage 1 plan.

## Why

Ranking by "likely to book" contacts many people who would book anyway, and people no message will move. What
matters is the difference outreach makes for each person: P(book if contacted) - P(book if left alone). Only the
holdout shows the second half, so this is learned from the outreach group against the holdout.

## The model

- Data: every recall and treatment target with a result so far, outreach group and holdout (intention to treat),
  features as known the day they were picked (visit history, open and declined treatment, contact on file, payer
  type, age, segment). Never language, zip, neighborhood or sex
- Model: logistic regression with every feature also crossed with "was contacted" (an S-learner with
  interactions), L2-regularized. A few hundred holdouts a month are too few for two separate tree models to learn
  a difference; the shared terms learn who books anyway, the crossed terms learn who outreach moves
- Calibration: raw predictions from small holdouts are far too spread out. On data the model was not fit on, a
  least-squares slope measures how much of the spread is real (taken one standard error low), and predictions are
  shrunk to it around the measured lift
- Each success counts at what it is worth: a visit for recall, the item's value for treatment

## When outreach uses it

It is only considered once a group has 300 held-out patients (about two months at a group office, longer at a
solo office). Graded with 5-fold cross-fitting (every patient scored by a model that never saw them) against two
alternatives: the order outreach already uses (recall: least likely to book on their own first; treatment:
expected value) and a simple rule (the lift measured in each segment). Outreach switches to the model's order
for a group only when:
- it finds more than both alternatives (Qini: extra successes found contacting people in its order, against
  random order)
- the patients it ranks in the top half really do show more lift than the bottom half
- it beats the usual order in 90% of bootstrap resamples

Then recall goes to the patients it expects to move most, and treatment by item value x uplift (the margin
outreach adds). Training uses every month of outreach so far.

Where it shows: `uplift_scores` per office (uplift, chance if contacted, chance alone, trusted), each fit in
`sadhana_meta.uplift_models`, a line per group in the agent's output, and "Who outreach moves" in the monthly
report (lift among the top half against the rest, and whether it is used yet).

## Graded against the hidden truth

The simulator knows how much outreach moves each patient (from hidden traits: responsiveness, trust, price
sensitivity, segment). Scorecard checks, for any group whose model outreach would use:
- its uplift ranks patients like the truth (rank correlation 0.1 or more)
- contacting its top picks (as many as were contacted that month) moves at least as much as the usual order

## What the first runs show

One 20-day pilot is not enough. On every scorecard run the gate stays closed: the model often ranks better than
the usual order against the truth (rank correlation 0.3-0.4 for treatment at some offices) but not reliably, and
the gate cannot tell which runs those are from the office's own data. Three months at the group office (2,000
contacted, 600 held out) was still not enough. The checks guard against the expensive mistake: switching on a
model that is noise. In an early version that needed only 100 held out, the no-show scenario switched on a
treatment model that beat the usual order in 96% of resamples on its own data, yet would have found 9% less value
than the usual order against the truth. Hence the 300 minimum.

The reason: how much outreach moves people varies less between patients than the noise in a month of results
(true recall uplift averages about 16 points, varying by about 3.5 between patients).

Two findings from the truth, for later decisions (not changed here):
- The usual recall order, least likely to book on their own first, ranks against the truth on all three offices
  checked (rank correlation -0.08 to -0.19): patients who rarely come back on their own also answer outreach
  less. Regular patients, longer tenure and more completed visits go with more uplift
- For treatment, ordering by item value alone found 1-22% more true value than expected value (chance of booking
  alone x value), because the chance of booking alone says little about what outreach adds

Where this goes: an uplift model pooled across offices (v4, with BAAs and proper de-identification) has enough
data to learn who outreach moves; each office's own model then corrects it.
