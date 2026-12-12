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
