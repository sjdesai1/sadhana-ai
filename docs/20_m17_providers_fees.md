# Provider scorecards and fee schedule check

Item 10 of the stage 1 plan. Both appear in the monthly report, for the owner; neither is ever shown to patients.
Settings: `configs/practice.json`.

## Provider scorecards (last 90 days)

One row per provider:
- Everyone: completed visits, hours, production, collections, production per hour, and the share of visits on
  their schedule that were missed (no-shows and late cancellations)
- Dentists: treatment they diagnosed (items diagnosed at least 30 days ago, so patients had time to decide), how
  much was accepted, and the average value of an accepted item. Diagnosis is attributed to the dentist who saw the
  patient that day
- Hygienists: the share of their cleaning patients back or booked within seven months (pre-booking), the share of
  visits with periodontal care, and production against their hourly wage

Notes appear where a number is off target (common rules of thumb, adjustable): missed visits under 10%, 80% of
cleaning patients back or booked within seven months, 60% of diagnosed treatment accepted, hygiene production
about three times wage. Each note says what helps, from what the product already does.

## Fee schedule check (last 12 months of claims)

- Fees below what a payer allows: insurers pay the lesser of the fee and their schedule, so a fee under a payer's
  schedule loses the difference on every claim. Flagged with the claims affected and the money lost
- Codes billed at more than one fee: usually a fee schedule entry error
- Where write-offs go: total written off, the codes with the most, and payers allowing under 55% of the fee on
  average, as candidates to renegotiate or to weigh when deciding which plans to take

Comparing the office's fees with the local market needs paid fee data (v4); this check uses only the office's own
claims and the payer schedules on file.
