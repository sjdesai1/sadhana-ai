# Reason codes

Item 19 of the stage 1 plan. Every model score carries its top reasons in plain words, shown with the suggestion
it drives. Code: `models/reasons.py`. Wording: `configs/reasons.json`.

## The problem

A flag that says "62% chance of missing" asks the desk to trust a number. A flag that says "62% chance of missing;
why: 3 no-shows before, booked 41 days ahead, no cell phone on file" tells them what to do about it (call, get a
cell number) and lets them overrule it when they know better.

## How it works

- Each XGBoost score splits exactly into one contribution per input (TreeSHAP, built into XGBoost): the
  contributions plus a base value add up to the score on the log-odds scale. The reasons are the inputs pushing
  hardest toward what the suggestion is about, so they are the model's own, not a story told after the fact
- Direction: each score is explained the way it sits against the model's average, up when above and down when
  below, stored with the reasons (`scores.reasons_toward`). That lines up with the suggestions on its own: a visit
  flagged at risk sits above average (why the chance of missing is high), a recall target below (why they are
  unlikely to book on their own), and treatment either way ("what points to a yes" or "what holds it back"). The
  huddle shows reasons only when they point the way its flag does. Explained in one fixed direction, a low-risk
  visit had little to say about why its risk is high: 6.5% of the group office's treatment items and some hidden
  offices' visits had no reasons at all
- Worded from the patient's own value: "2 no-shows before", "8 months overdue for a cleaning", "about $410 out of
  pocket". A value with no sensible wording ("0 no-shows") is skipped, so a reason always reads as a reason
- Top 3 per score, stored with the score (`scores.reasons`) every night
- Cosmetic interest is cross-fitted, so each patient's reasons come from the fold model that scored them, the one
  that never saw them
- Where they show: the huddle sheet (at risk, likely to leave, cosmetic interest, as "why: ...") and the planner's
  recall and treatment offers ("overdue for a cleaning; unlikely to book on their own: ..."). `make models` prints
  an example per model

## What is never shown

- Who the patient is: age, how they pay (cash, Medicaid), secondary insurance, child record. These stay model
  inputs where they help the prediction, but the desk acts on what happened, not on who someone is; a reason like
  "Medicaid" next to "likely to miss" invites treating a patient differently for who they are
- Month: a calendar effect nobody can act on
- Reasons never go to a patient. Texts carry no reasons

## Scorecard checks

- `reasons.share_of_scores_with_reasons_min` at least 95%: every model in use explains nearly every score
- `reasons.raw_names_shown` 0: never an input's code name or an unfilled template on a sheet

## Limits

- A contribution says how the model used an input for this person, not what would change the outcome: "booked 41
  days ahead" does not mean booking closer would keep them
- When two inputs carry the same signal (no-shows and miss rate), the model may split credit between them, so the
  words can shift from night to night for the same patient
- A weak model's reasons are as weak as the model: a missed-visit model at AUC 0.6 explains a modest ranking. The
  gate that keeps weak models out of the product (cosmetic interest below 0.6) keeps their reasons out too
