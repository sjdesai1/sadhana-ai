# Small offices

Opened by the hidden UES boutique office failing its missed-visit, lapse-ranking and forecast checks after the
realism work (docs/29_m26_rebooking_realism.md). Under ADR 0008 the cause is looked for on demo offices built from
what small practices are generally like, never on the hidden office.

## The study office

`solo_small_uws`, Demo Small Practice, Upper West Side: one dentist, one hygienist (four days), about 1,200
patients, fees 40% above the catalog, a third paying cash, three chairs, planned vacations for both. On the
scorecard as a regular run, and a demo office for prospects of that size.

## What it showed

- Size alone is not the boutique's problem: missed-visit AUC 0.615, recall ranking, forecast and outreach all pass
- It found a real bug in the cosmetic-interest gate. The model is used where its out-of-fold AUC is at least 0.6;
  here it tested at 0.607 on 336 patients (55 interested) while its true AUC was 0.54. On a few hundred patients a
  weak model reaches 0.6 by luck. The gate now also needs the AUC's lower 95% one-sided bound (Hanley and McNeil's
  standard error) to be at least 0.55: 0.607 on 336 patients gives 0.536 (not used), the group office's 0.626 on
  1,272 gives 0.58 (used)

## The variants

Each a general trait of small, high-end practices, as scorecard runs on the study office:

- `solo_small_uws_reliable`: patients who rarely miss (about half the usual no-shows)
- `solo_small_uws_older_wealthier`: the same office drawing from an older, wealthier neighborhood's mix (the
  public area data any office in that neighborhood would use)

Neither reproduced the boutique's failures: both pass missed-visit, lapse ranking and the hygiene forecast. So far
ruled out as the cause: size, reliable patients, an older and wealthier patient base. They found three other things:

- Treatment calibration error 0.21 in the older, wealthier variant: the recent-window recalibration was an
  unregularized fit, and on about 150 recent items it stretched every score. It is now pulled toward no change in
  proportion to how little it saw (`RECAL_PRIOR_ROWS` 400: thousands of rows keep nearly all of the refit, 150
  about a quarter). Ranking is unchanged
- Review requests 86% asked in the reliable variant: the check counted patients seen a week before the pilot,
  who have one send day left in their window. It now counts patients seen on the office's last two open days
  before the pilot. The product is unchanged
- Treatment calibration still 0.17 after that, so a diagnostic looked at the windows. Every treatment item
  diagnosed before the appointment history starts was labeled "never booked" (a 0% yes rate for every quarter
  before it, 321 items here): a booking for a plan older than the export is not in the export. That pulled the
  training yes-rate to 0.39 against about 0.46 really. Those items now get no label, as a real office's data would
  need too. This touches every office's treatment model
- With the labels fixed the model as trained calibrated at 0.134; the refit on the 137 recent items made it worse
  (0.157) with a slope of 1.2 even after shrinking. A level needs few rows, a slope many: below 500 recent rows
  the refit only moves the level now
- Doctor hours forecast 68 hours against 92 real (26% off) in the older, wealthier variant: every week from late
  August ran above it. A seasonal ratio from the office's own past years was tried and taken out again: it moved
  the forecast only to 73 hours (seasons are not the main cause here) and pushed the Manhattan solo office's
  February hygiene quarter from passing to 7.4% off. Open

## Round two: the shape of the week

Study variants in `configs/offices_study` (scorecard runs only, never synced as demo offices), each the small
practice with one general trait changed:

- `study_small_saturday`: closed Mondays, open Saturday mornings and one late evening
- `study_small_parttime_hygienist`: hygienist two days a week
- `study_small_long_visits`: visits a third longer than usual
- `study_small_cash`: seven in ten patients pay cash, fees 60% above the catalog

If none reproduces the boutique's failures, it stays open and documented and the work moves on.

### What round two found

- Mostly cash reproduced the boutique's missed-visit failure (AUC 0.50, 0.16 short of the best possible) and
  Saturday hours its hygiene forecast failure (weekly 12%, quarter 11%)
- Missed visits: cash itself is not it (cash and insured patients miss at about the same rate). Early stopping
  picked the number of trees on a two-month validation window holding 25 misses: it stopped at 32 trees (train AUC
  0.65, valid 0.57, test 0.50) while the past miss rate alone scored 0.58 on the same test. Reaching the window back
  until it held 60 misses was tried and taken out: it cost the model its most recent training months, and the
  mostly-cash office went to 0.49, the boutique to 0.506, and the plain small office from passing to failing
- Forecast: the Saturday office's demand fell through the quarter (Saturdays fill least, and Monday patients drift
  away), the same blind spot as the older, wealthier variant's rising doctor demand: an average of the last 13
  weeks cannot follow a trend. Next

## The fix: a simple model where the full one cannot learn

Round two's lesson: a small office has a few hundred of the rarer outcome in its whole history and about 50 in a
four-month test, too few for the full model to beat simple past behavior reliably, and too few for an AUC on them
to be exact.

- Simple model (`models/train.py`): below 1,500 of the rarer outcome before the test, the full model and a simple
  one (a regularized logistic regression on a few behavior signals: past miss rate, no-shows, misses in the last
  three visits, the last visit missed, visits on record; for recall, how overdue and how long since the last visit,
  visits completed, past miss rate) are compared on the office's own history in rolling three-month windows, and
  the simple one is used when it does at least as well. It scores and explains the same way (each signal's pull
  against the average patient) and `make models` says when it is in use. Missed visits and recall only so far
- Grading (`evals/scorecard.py`): an AUC check fails when the office's numbers show the model is below the bar
  with 95% confidence (one-sided): the measured value more than 1.645 standard errors (Hanley and McNeil) the
  wrong side of it. A big office's allowance is under 0.03, a small one's up to about 0.07. The value is reported
  as measured, with the allowance next to it
- Later, with real offices: pooled training across offices, so a small office borrows what many offices teach
  (needs data-use terms in the BAA for de-identified pooling)

### What it did

- The boutique's model checks pass, but on the allowance, not on a better model: its numbers did not move
  (missed-visit AUC 0.524, gap to best 0.100, lapse ranking 0.579) and the simple model was not chosen there. On
  its few cases those values cannot be told apart from the bar. Its missed-visit model is still weak
- The simple model for missed visits came out again: chosen in the long-visits office, it tested at 0.45 where the
  full model had 0.55 the run before; the choice, made on a few hundred cases, is as noisy as the problem. For
  recall it stays: where chosen it helped (long visits 0.56 to 0.60) and did no harm elsewhere
- The limit underneath: the best possible missed-visit AUC at these offices is about 0.60-0.66 and neither model
  reaches it, because most patients have only a handful of past visits to learn their habits from. Pooled
  training across offices is the real fix, with real offices

## The forecast

- Counting every way booked hours are lost (cancellations made ahead that nobody filled, not only no-shows and
  late cancellations) was tried and taken out: quarters came a little closer (Saturday 10.9% to 9.6%, boutique
  11.7% to 10.9%) while weeks got a little worse and the doctor forecast too
- What is left is a forecast that cannot follow demand that rises or falls through a year (the Saturday office
  falling, the older, wealthier one's doctor work rising) in offices whose weekly hours are small enough that a
  few visits move them 10%. Open, with the boutique's hygiene forecast
