# Status

The single place to pick up the build. Updated in every PR.

## Roadmap

Testing stages, all inside product v1:
- Stage 1: the whole product, built and demoed on the two demo offices
- Stage 2: the same product tested on more and different simulations (hidden test offices, scenarios, stress)
- Stage 3: real data, starting with Open Dental's demo database, then a pilot office

Product versions (v1 launch, then v2 to v5), pricing and verticals: `docs/strategy/roadmap.md`

## Where things stand

- Milestone 0 (local stack, CI/CD) and 1 (economics engine): done, released as 0.1.0
- Milestone 2 (simulator): done, parts 1 to 5, released as 0.2.0
- Milestone 3 (data layer and sync): done, released as 0.3.0
- Milestone 4 (benefits engine and payer scorecard): done, released as 0.4.0
- Milestone 5 (nightly models): done, released as 0.5.0 (missed visit, recall self-book, treatment acceptance,
  next-best item)
- Milestone 6 (optimizer): done (slot plan for the next two weeks, at-risk visits, opportunities board, 90-day
  plan backtested on past quarters, overbooking where it pays)
- Milestone 7 (agents): part 1 done (messaging engine, outreach agent, holdout groups, measured lift); part 2
  done (reply agent, booking by text, real-time refill, front desk queue with approvals and escalation)
- Release 0.6.0 (optimizer and agents): tagged
- Milestone 8 (evals): done (the scorecard across 9 offices and scenarios, graded against hidden truth)
- Payer rates learned from paid claims, with payers paying under their schedule flagged
- Milestone 9 (reports): done (the monthly office report and the return on the fee)
- Simulator tuned to published benchmarks (docs/12_benchmarks.md)
- Lift by segment, likely ranges on recovered, a better-regularized missed-visit model
- Churn model, lifetime value and value at risk per patient, the call list, a report section
- Uplift model with a gate: used only when it beats the usual order on patients it was not fit on
- The office's market from seven free public sources (`make market`), a "Your market" report section
- Year-end insurance push: covered cleanings first, benefits-left notes for the dentist, cosmetic for review
- January restart list and outreach; back-to-back family cleaning offers in the slot plan
- Earlier-time waitlist: WAIT replies, freed slots offered to the waitlist first, moves cascade
- Provider scorecards and the fee schedule check in the monthly report
- Morning huddle sheet (`make huddle`, `/offices/{id}/huddle`) with front desk alerts
- Weekly owner digest (`make digest`, `/offices/{id}/digest`) with practice health and the postcard list
- Cosmetic interest model for opted-in adults, a huddle note for the dentist, never a message
- Same-day treatment: open time next to a patient's own booked visit for their diagnosed work
- Insurance-aware booking: no offer or booking before insurance pays; work past this year's max waits for January
- Emergency and new-patient holds from short-notice demand, released the day before
- Reminders by risk: office reminder only for reliable patients, a text for most, a text and a call for likely no-shows; no reply to the reminder raises the chance the day before (measured on the office's own confirmations)
- Doctor exam routing on the huddle sheet: the free doctor near the end of each cleaning, conflicts flagged
- Schedule blockouts everywhere: staggered lunches, doctors' charting time, vacation and course days
- Rebooking for a closure or a provider out (item 20); simulated sick days, visit drift, late arrivals, desk limits; observed holidays and each office's own closures
- Reason codes: every model score carries its top three reasons in plain words, on the huddle sheet and the plan (item 19)
- Win-back for patients gone 18 to 60 months, ranked by value if they come back, with its own holdout (item 21)
- Review requests to every patient after a visit, once a year, no gating and no reply that confirms a patient (item 22)
- Small offices (docs/33_m30_small_offices.md): a demo office of one dentist and one hygienist, study variants on the
  scorecard, a stricter cosmetic gate, a simple recall model where the full one cannot learn, AUC checks graded with
  an allowance for small samples
- Demo mode, part 1: `make demo` runs the whole product on the demo offices and writes a start page,
  `outputs/demo/index.html` (docs/34_m31_demo_mode.md)
- Recovered measured over 90 days (bookings only moved earlier no longer count), the report led by the 95% low
  end ("at least"), graded against the truth on the scorecard
- Lift pooled across offices that share a `lift_pool` (the demo offices now, the pilot offices later), applied to
  each office's own patients; graded against each office's truth after the last scorecard run
- Outreach effects checked against published trials (docs/12_benchmarks.md): the simulator sits in range; the
  planner's assumed lifts halved to match (recall 15%, treatment 7%) and it uses the pooled lift
- Last updated with: benefits reminders all year, by each patient's own plan year (docs/37_m34_plan_years.md)

## Known limits

Small offices, from the study (docs/33_m30_small_offices.md). On the scorecard 10 of 16 runs pass; these fail and
stay open until pooled training and forecasting across offices at the pilot (needs data-use terms in the BAA):
- Missed-visit ranking: a few hundred misses in an office's whole history is too few to learn each patient's
  habits; the mostly-cash study office's gap to the best possible is 0.16, and the boutique passes only on the
  allowance (AUC 0.524)
- Churn calibration in the part-time hygienist, long-visit and mostly-cash study offices: too few patients leave
  in a year for the predicted rate to settle
- Recall ranking in the long-visit study office (AUC 0.60, just under the bar)
- Cosmetic interest calibration in the older, wealthier small office (0.1015 against 0.1, on 336 patients): more
  cosmetic items on the charts put the model in use there, and its calibration sits at the noise of a sample that
  size; its ranking is sound (AUC 0.65, 0.72 against the hidden truth)
- The forecast cannot follow demand that rises or falls through a year: doctor quarter in the older, wealthier
  variant (27% off), hygiene week and quarter and doctor quarter in the Saturday office
- The boutique's hygiene forecast (14% off by week, 12% by quarter)

## Next

Stage 1, before demo mode (product v1). Each item adds its own scorecard checks (22 items):
1. Simulator tuned to published benchmarks: done
2. Outreach lift by segment: done (docs/13_m10_segments.md), with honest ranges on recovered revenue
3. Churn and lifetime value: done (docs/14_m11_churn.md), active patients likely to leave, ranked by value at risk
4. Uplift model: done (docs/15_m12_uplift.md), graded against the usual order; one office's month is not enough yet
5. Market report: done (docs/16_m13_market.md), census moves and income, daytime workers, CDC dental visit rates,
   dental shortage areas, new buildings, nearby dentists and new practices, transit, insurance mix
6. Year-end insurance push: done (docs/17_m14_year_end.md). Oct to Dec: the covered checkup for patients with benefits left, a "benefits left"
   note to the dentist on the day's schedule, opt-in cosmetic only with marketing consent, paid out of pocket and
   approved by the dentist
7. January restart: done (docs/18_m15_new_year_family.md), patients who maxed out or deferred work, when new
   benefits start
8. Family scheduling: done (docs/18_m15_new_year_family.md), back-to-back times for the rest of the household
9. Earlier-appointment waitlist: done (docs/19_m16_waitlist.md), patients reply WAIT; freed slots go to them first
10. Provider scorecards and the fee schedule check: done (docs/20_m17_providers_fees.md)
11. Daily huddle sheet and front desk alerts: done (docs/21_m18_huddle.md), at-risk visits, balances to collect at check-in, insurance to
    re-check, patients who left without their next visit booked
12. Weekly owner digest and metrics: done (docs/22_m19_digest.md), production pace, new patient retention, aging claims, pre-booking rate,
    perio upkeep, recall lists for postcards
13. Cosmetic interest model: done (docs/23_m20_cosmetic.md), only patients with marketing consent; results to the dentist
14. Done (docs/24_m21_same_day.md): Same-day treatment: a hygiene patient with diagnosed work and a doctor gap now
15. Done (docs/25_m22_insurance_booking.md): Insurance-aware booking: split work across benefit years when it saves the patient money
16. Done (docs/26_m23_holds.md): Emergency and new-patient slot holds, released the day before
17. Done (docs/27_m24_reminders.md): Reminders by risk: more for likely no-shows, fewer for reliable patients
18. Done (docs/28_m25_exam_routing.md): Doctor exam routing during hygiene visits
19. Done (docs/30_m27_reason_codes.md): Reason codes: every suggestion shows its top reasons in plain words
20. Done (docs/29_m26_rebooking_realism.md): Closure rebooking: a storm closure rebooks everyone affected in one go, and a provider out sick
21. Done (docs/31_m28_win_back.md): Win-back for lapsed patients: no visit in 18 months or more, a "come back in" cleaning campaign with its own
    holdout and measured lift, ranked by lifetime value; patients the office marked as gone are never contacted
22. Done (docs/32_m29_reviews.md): Review requests: a text after a completed visit asking for a Google review; every patient asked, never only
    the happy ones (Google bans review gating); no reply from the office that confirms someone is a patient

Then demo mode, then pilot readiness, which closes stage 1.

Demo mode (2 parts):
1. `make demo`: the whole product on each demo office in pipeline order, and a start page with the report's
   headline and links to the report, huddle sheet and digest: done
2. The walkthrough for a dentist, the order to show the pages in and what to say about each: after the revenue
   items below

Revenue items folded into v1 (one branch each, in order; each measured on the report against a held-back group or
flagged against not flagged):
1. Outreach effects against published trials: done
2. Clinical gap checks on the huddle sheet (docs/35_m32_care_due.md): done. For the dentist and hygienist only: preventive care the plan covers
   and the patient is due for (bitewings, full X-rays, children's fluoride, sealants), gum disease with no deep
   cleaning, Arestin, desensitizing, declined treatment to present again (oral cancer screening adjuncts left out:
   not clinically appropriate as a routine charge)
3. Treatment acceptance (docs/36_m33_electives.md): done. Elective and cosmetic items with codes of their own,
   the catalog as the one list of cosmetic codes, cosmetic follow-ups timed to the seasons, and cosmetic work that
   shares codes with needed care (bonding, tooth-colored replacements, gum contouring) marked by how the dentist
   charted it. Sleep apnea appliances wait for v2 billing (medical insurance); Botox and fillers stay off until NY
   scope of practice is checked
4. Patient outreach. Part 1 done (docs/37_m34_plan_years.md): benefits reminders all year, each patient before their
   own plan year resets (simulated plan years now, from the office's insurance data at the pilot, from the payer
   with v2's eligibility check). Part 2a done (docs/38_m35_new_patients_and_funnel.md): new patients who never came
   back, the outreach funnel on the report (messaged, replied, booked, came), new-patient numbers (first visits
   kept, back for a second visit, first-exam acceptance). Part 2b: referral asks, balance reminders, lab cases
   back with no visit booked to place them (crowns, bridges, night guards, retainers, aligners, dentures: a text
   to book, a huddle and digest line), and a check that the same message never goes to the same person twice,
   and referral asks that record who referred each new patient
5. Owner report: payer mix review, work referred out, when to add hygiene hours, schedule template advice,
   new patients by source (ads, promotions, referrals, insurance directory, walk-ins: how many, how many came
   back, first-year spend; from the practice software's referral source, simulated until the pilot)

Pilot readiness, items found so far:
- Benefits left are an estimate until v2: the plan's max less this office's own claims this plan year (misses
  care elsewhere and plan changes). Never in a patient text; labeled "estimated" for the office. v2 eligibility
  check: 270/271 through a vendor API (Stedi, Vyne/Onederful, or Zuub for fuller answers), run before visits and
  monthly for patients near their reset; needs a BAA, the office's NPI and tax ID, and a vendor picked by coverage
  of the office's top payers (NY Medicaid has its own system). Use the office's existing checks if it pays for
  them. The estimate stays where a payer leaves out the remaining max
- The report's running total since the office started, its "at least" narrowing month by month (pooling cannot
  help the first office while it is the only one)
- Real holdout results come in over 90 days: count a month's targets once their 90 days have passed, and label the
  figure for a month still in progress
- Data-use terms in the BAA that cover pooling lift counts across offices (and pooled model training)
- Financing offers, built with the first office's financing partner and terms; its held-back group measures the
  effect (no published figure to simulate)
- A membership plan for cash patients, built with the office's own price and terms; recurring payments with v2
  billing, and the state's rules for these plans checked
- Cash fees against the area, once a source of area fees is chosen (FAIR Health or the ADA fee survey, both paid)
- Check the simulator's assumptions against the first office's history: how often due care is skipped, how many
  overdue patients book on their own within 90 days, how often a flag gets care done, cosmetic timing

Before launch, after the build (one at a time):
- Conversations with dentists and office managers in the territory
- Practice software access: Open Dental first; Dentrix and Eaglesoft partner programs, or an integration hub
- Texting registration (10DLC), started weeks before the pilot
- Cyber and errors-and-omissions insurance, a breach plan; SOC 2 later for dental groups
- Trademark and domain for Sadhana AI
- Support setup and monitoring (sync failures, model drift)
- A sales partner
- Cost meter and caps per office (target about $150 a month to run)

Stages 2 and 3 as in the roadmap; code walkthrough of every milestone at the end.

## Latest benchmark run (`make sim`, seed 42; sources in docs/12_benchmarks.md)

| Metric | Solo Manhattan | Group Queens | Benchmark |
| --- | --- | --- | --- |
| No-shows, last 12 months | about 5% | about 5% | 3% DSO average (Catalyst Index 2026); solo a little higher |
| Late cancels | 3.6% | 3.8% | 5% cancellations (Catalyst Index 2026) |
| Case acceptance | about 59% | about 51% | 45% (Catalyst 2026) to 61% (Levin 2016) |
| Returning within 18 months | about 65% | about 60% | 58% groups, 70% solo (Catalyst 2026) |
| Hygiene chairs full | 84% | 84% | 80-90% |
| Doctor chairs full | 59% | 66% | 65-85%; the gap is what the product fills |
| New patients a month | 22 | 62 | 20-30 per dentist |
| Active patients overdue, nothing booked | 24% | 32% | a fifth to a third |
| Unscheduled treatment | about $1.0M | about $3.9M | $500k-$1M+ per dentist |
| Emergencies seen | about 7 a month | about 25 a month | several a week per dentist |
| Gross production, last 12 months | about $1.29M | about $3.27M | $0.8-1.5M per general dentist |
| Write-offs | 32% | 46% | PPO 25-40%; more with Medicaid |
| Collected of net production | 99% | 100% | 95-98%; collections lag production |
| Claims denied the first time | 8.6% | 8.6% | 5-10% |
| Unused benefits per active insured patient | about $1,110 | about $1,170 | most never reach their max |

Hidden test offices: see `docs/03_m2_simulator.md`, part 5.

## Open decisions

- Vertical-neutral naming (customer, resource, optional payer) before adding a second vertical
- Office configs' `active_patients` now means patients on file at the start; rename when convenient
- Small offices: pool model training across offices (pooled priors) so a solo office borrows strength
- Open since the realism work (docs/29_m26_rebooking_realism.md): the hidden UES boutique office fails its
  missed-visit, lapse-ranking and forecast checks; being studied on a small-office demo office, not on it
  (docs/33_m30_small_offices.md)
- Vertical order and pricing: `docs/strategy/roadmap.md`. Reservation-based restaurants and ticketing stay parked
  (platform lock-in); POS-based restaurants, bars and retail come after the appointment verticals
- Messaging after a text STOP: email only for visit confirmations (decision 0011); review with counsel before
  launch. Postcards as another channel, later
- Reviewed translations beyond English and Spanish before the first office with many speakers of another language
- Treatment decisions ignore the annual max (the money step applies it afterward); feed remaining benefits into
  decisions when the benefits engine is built

## Running locally

- `make sim` builds the demo offices; `make up` starts Postgres and the stack (run it again after code changes
  so the app image rebuilds); `make sync` loads them; `make db` opens a SQL prompt
- `make models` trains, tests and scores the models for the demo offices; `make optimize` plans the next two
  weeks and the next 13; `make evals` runs the scorecard (about 9 minutes); `make report` writes the monthly report; `make outreach` runs a simulated outreach pilot and measures the lift
- API docs at http://localhost:8000/docs: office summary, overdue, unscheduled treatment, unused benefits,
  year-end list, patient benefits and estimates, payer scorecard, next-best item per patient, slot board,
  outreach summary, inbound replies, cancellations, front desk queue, 90-day plan, payer check, monthly report
- Database tests skip when Postgres is not running; CI always runs them

## How work happens

- One PR per change, one step at a time: unzip, `make format`, `make check`, `make sim`, commit, push, PR, merge
- Files are the record: configs, decision records, this file, the changelog and the spec. Chat is only where work
  gets asked for
- A new session starts by reading this file, `CHANGELOG.md` and `docs/decisions/`
