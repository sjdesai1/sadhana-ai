# Cosmetic interest model

Item 13 of the stage 1 plan. A nightly model (`cosmetic_interest`, run by `make models`) that ranks adults who
opted in to hear about cosmetic options by how likely they are to be interested. The result is a note for the
dentist on the morning huddle sheet. It never sends anything to a patient.

## Who is in it

- Only adults (18 and over) who opted in to marketing (`marketing_consent`), with a completed visit. Nobody else
  is scored or used for training; the scorecard checks that none are (`scored_without_consent` must be 0)
- An office with too few opted-in patients (under 60, or under 10 who have asked or 10 who have not) gets no
  model that night, and no scores
- A model that does not clearly beat a coin flip at the office (out-of-fold AUC under 0.6) is trained and graded
  but not used: no scores are stored and the huddle shows no cosmetic notes. The scorecard found this: the hidden
  Bronx office, with few opted-in patients, got a weak model that would still have flagged visits. The fix is the
  gate, not a lower bar (hidden offices are graded, never tuned on: decision 0008)

## What it learns from

- The label: a cosmetic item on the chart (asked about whitening, straightening or veneers: the codes in
  `cosmetic_codes`, `configs/messaging.json`)
- The features leave every cosmetic item out: age, secondary insurance, email on file, perio
  maintenance, visit history (visits, kept, missed, tenure, days since the last visit), and diagnosed work that
  is not cosmetic (items, accepted, declined, smoothed acceptance share, elective items and how many accepted)
- Never language, zip, neighborhood or sex (the scorecard counts protected inputs across every model)
- No payer type either: for who hears about cosmetic options it stands in for income (Medicaid was the top input
  before it came out), and options are never steered by income

Interest is a trait rather than an event in time, so there is no past/future split. The opted-in patients are
split five ways, each fifth scored by a model fit on the other four (cross-fitting), and the AUC and calibration
are on those out-of-fold scores.

## Where it shows up

The huddle sheet flags a booked visit when the patient opted in, ranks in the office's top fifth
(`cosmetic_top_share` in `configs/practice.json`), still has marketing consent today, and has nothing cosmetic on
the chart yet: "opted in to hear about cosmetic options and likely interested: the dentist may mention them if it
fits". Patients who already asked are on their chart and in the treatment flag.

No messaging, outreach or optimizer code reads these scores (a test checks the source). Cosmetic follow-up texts
stay as before: only diagnosed cosmetic items, only with marketing consent, and only after the dentist approves.

## Scorecard

- Where the model is in use: `models.cosmetic_interest.auc` at least 0.55 and calibration error at most 0.1 (out
  of fold), and the truth AUC below. Where it is gated: `scores_while_gated` equal to 0
- `models.cosmetic_interest.truth_auc` at least 0.55: on opted-in patients who have not asked, the score against
  the simulator's hidden interest (high = above 0.6). This is the group the flag is for
- `models.cosmetic_interest.scored_without_consent` equal to 0

First thresholds, set before any run and to be confirmed on the demo and scenario offices only (hidden test
offices are graded, never tuned on: decision 0008).
