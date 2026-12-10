# Doctor exam routing during hygiene visits

Item 18 of the stage 1 plan. Which doctor checks each cleaning patient, and when, planned for the day on the huddle
sheet. Code: `practice/exams.py`. Settings: `exam_window_minutes` and `conflict_wait_minutes` under `huddle` in
`configs/practice.json`.

## The problem

Most cleanings end with an exam by a dentist. In most offices the hygienist finishes, then waits for whichever
doctor gets free: the patient sits in the chair, and the next cleaning starts late.

## How it plans

- Every cleaning with an exam code (periodic D0120, perio D0180, new patient D0150) gets one, the length from the
  procedure catalog (10, 15 or 20 minutes)
- Cleanings in the order they end; each takes the doctor who can fit the exam with the least wait, starting from
  20 minutes before the cleaning ends, so it fits inside the cleaning when a doctor is free then
- Slack, because a day is not an assembly line: 3 minutes each way between rooms around every exam (walking over,
  gloves, a look at the chart), and doctor procedures assumed to run 5 minutes past their booked end. Both are
  settings (`transition_minutes`, `overrun_minutes`); the usual-way comparison uses the same slack
- Ties go to the patient's own dentist (the doctor they last saw), then whoever has done fewer exams that day
- A doctor is busy during their own booked visits (and the agents' bookings), lunch and exams already planned;
  never double-booked
- Except one step-out window in each longer doctor visit (40 minutes or more), from 4 to 20 minutes in: the dentist
  numbs the patient and steps out while the anesthetic takes effect, which is how offices fit exams in. Without
  it, the first run left most exams waiting after the cleaning (11 of 19 conflicts at the group office). An office
  that does not work this way turns it off (`step_out` in the settings). The usual-way comparison gets the same
  windows, so the minutes saved stay fair
- A wait over 10 minutes after the cleaning, or no doctor free before closing, is a conflict on the sheet, so the
  desk can move a visit or warn the patient

## On the huddle sheet

The exam plan (time, doctor, hygienist, patient, exam, any wait), the conflicts, and the minutes patients wait after
their cleanings in all, against the usual way (the patient's own dentist called when the cleaning ends, waiting
until free). `make huddle` prints the same.

## Breaks, staggered lunches and time off (the whole schedule)

A real schedule is not one lunch hour and open time otherwise. The office calendar (`office_calendar.py`) now
reads three more things from the office's settings, as practice software keeps them as blockouts on each
provider's column, and everything that books or plans respects them (the simulator's history, the slot plan,
booking by text, holds, same-day offers, exam routing, capacity in the forecast and reports):

- `lunch_by_provider`: staggered lunches, so the office keeps seeing patients over lunch; others take the office
  lunch
- `blockouts`: recurring time off the schedule for everyone, a column or named providers, on some or all days. The
  demo offices block 15 minutes of doctors' charting before closing. The morning huddle happens before the first
  patient and hygienists take breaks in gaps and no-shows, so the demo offices do not block those: a first try that
  did chopped each hygiene day into stretches too short for a cleaning plus room turnover, and lost about a
  quarter of hygiene time, which real offices avoid
- `time_off`: dated vacation and continuing-education days per provider; they are off the schedule those days.
  The demo offices have two weeks of vacation and two course days per clinician a year

In the pilot these come from the office's own practice software. The hidden test offices keep their simpler
schedules (they are graded, never changed to suit the product).
