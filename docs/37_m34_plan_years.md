# Benefits reminders all year

Step 4 of the v1 revenue items, part 1. Insurance benefits reset when each patient's own plan year ends, not always
December 31, so the reminders run all year, each patient in the three months before their own reset.

## The plan year

- `benefits` gets `starts_on` and `resets_on`: the plan year running, and the day the next one starts. A row without
  them is a calendar-year plan (January 1)
- One rule picks the plan year running on a day (`sadhana.data.queries.CURRENT_PLAN`), used by every reader: the
  benefits engine, the year-end and new-year lists, the huddle's insurance re-check, unused benefits and outreach
- At the pilot the dates come from the office's insurance data; with v2's eligibility check, from the payer

## What follows each patient's own plan year

- Covered checkups and the benefits-left notes for the dentist (`optimizer/year_end.py`): a patient is listed in the
  92 days before their plan's last day (`window_days`), cleanings counted since their plan year started. Before, the
  list ran October to December only
- The line in the message: "Your insurance benefits for this plan year reset after Jun 30" (or Dec 31, Sep 30), in
  the patient's language
- The next-best pick's reason: "$X of insurance expires Jun 30", only for patients within the window
- The new plan year restart (`optimizer/new_year.py`): listed from a month before the reset (for the desk to
  pre-book) to two months after; texts start on the reset. Before, December to February only
- The huddle's "re-check insurance: new plan year" flag in the first weeks of each patient's own plan year
- The report and the 13-week plan: "insurance resetting in the next three months"

Reminders are measured like the rest of recall and treatment: against the held-back group.

## In the simulator

Employer plans (PPO and premier) start their plan year January 1 for 80% of households, July 1 for 12% and October 1
for 8% (`simulator/money.py` `PLAN_YEAR_STARTS`), fixed per household and payer; Medicaid and cash run on the
calendar year. The annual max and deductible accrue by plan year. An assumption until the office's insurance data
gives each plan's dates.

Not modeled: patients rushing to use benefits before a July or October reset. The history's year-end pull (insured
patients booking in January and February) and the year-end boost to accepting treatment stay on the calendar year,
so the simulator understates the pull for non-calendar plans.
