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
- Ties go to the patient's own dentist (the doctor they last saw), then whoever has done fewer exams that day
- A doctor is busy during their own booked visits (and the agents' bookings), lunch and exams already planned;
  never double-booked
- Except one step-out window in each longer doctor visit (40 minutes or more), from 5 to 20 minutes in: the dentist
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
