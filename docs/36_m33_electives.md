# Elective and cosmetic work

Treatment acceptance, step 3 of the v1 revenue items, in parts: this one adds the elective and cosmetic items that
have codes of their own, makes the catalog the one list of what is cosmetic, and times cosmetic follow-ups to the
seasons people want them.

## Added to the catalog

| Code | Item | Fee (estimate) | Cosmetic |
| --- | --- | --- | --- |
| D9975 | Take-home whitening, per arch | $300 | yes |
| D2960 | Resin veneer, direct | $1,000 | yes |
| D2961 | Resin veneer, lab-made | $1,400 | yes |
| D9970 | Enamel microabrasion | $250 | yes |
| D8080 | Clear aligners, teens | $6,000 | yes |
| D9941 | Custom sports guard | $300 | no, elective |
| D8703 | Replacement retainer, per arch | $350 | no, elective |

All are paid out of pocket (an ortho benefit may pay part of teen aligners) and not covered by NY Medicaid. With the
existing in-office whitening, adult aligners and porcelain veneers, that is 8 cosmetic codes. Each office offers
what its scope allows: aligners need an aligner-certified dentist and a scanner, like the existing ones.

## One list of what is cosmetic

Everything in the catalog's `cosmetic` category (`sadhana.data.catalog.cosmetic_codes`). Before, the same three
codes were written out in seven places (the planner, the next-best pick, the simulator, the cosmetic model,
messaging.json, year_end.json and new_year.json); now they read the catalog, and a test keeps messaging.json's copy
the same. Part 1 missed the two benefits configs, so until part 2 the year-end and new-year lists still treated the
new cosmetic codes as work insurance pays for; a test caught it when part 2 added items charted as cosmetic. Cosmetic work stays
opt-in only, waits for the dentist's approval before any text, and has no insurance line in the message.

## Timed to the seasons

`configs/messaging.json` `cosmetic_seasons`: in January (the new year), March to May (ahead of wedding season) and
November to December (the holidays) cosmetic items move up the follow-up list (weight x1.25), and down the rest of
the year (x0.8). Only the order changes. This is an assumption about timing, not a measured effect, and the
simulator does not reward it.

## In the simulator

After the history (so nothing else moves), each current patient's last exam notes elective items when they fit:
take-home whitening for 20% of adults with a cosmetic interest, veneers for a few, microabrasion, teen aligners for
6% of 12 to 17 year olds, sports guards for 5% of 8 to 30 year olds, a replacement retainer for 2%. They are
proposed and worked by the treatment follow-up like any other item.

## Part 2: cosmetic by how it was charted

Some cosmetic work shares its code with needed care, so the code alone cannot say which it is. The product now
decides by code or by how the dentist charted the item: priority "cosmetic" on the plan item
(`sadhana.data.catalog.is_cosmetic`). Every place that treats cosmetic work differently reads it: the opt-in rule
and the dentist's approval before any text, no insurance line in the message, the planner, refills, same-day
offers, the year-end and new-year lists (insurance never pays for cosmetic work), the next-best pick and its
seasons, the cosmetic interest model and the huddle sheet. At the pilot the priority maps from how the office marks
elective work in its practice software.

| Code | Charted as cosmetic when | Fee (estimate) |
| --- | --- | --- |
| D2330 | Bonding a chipped front tooth | $280 |
| D2391 to D2393 | Replacing a sound silver filling with a tooth-colored one | $300 to $450 |
| D2740 | Replacing a sound old front crown that shows a dark line | $1,800 |
| D4211 (new) | Evening out the gum line | $500 |

All elective items are noted at one of the patient's exams, any of them, so they build up over time as in a real
chart, not all at the last exam. That did not change the cosmetic model's calibration at the older, wealthier small
office: with more cosmetic items charted the model is now in use there, and its calibration (0.1015 against a bar
of 0.1, on 336 patients) is at the noise of a sample that size. Recorded as a known small-office limit in STATUS.

Treatment follow-up's measured lift came out near zero at all three demo offices on the run after part 2 (0.5%,
1.3%, 1.9%). Split by item, cosmetic follow-ups were a small share (5 to 85 per office), so they were not crowding
out needed care. Across recent runs the same lift has measured from -7% to 13% at these offices: with 100 to 180
held back, its standard error is about 5 points, so a run of low draws at all three is within chance.

In the simulator, after the history: adults with a cosmetic interest, only on teeth with nothing else open, a few
percent each (12% of those with an old filling of 10 years or more). The same codes for decay stay needed care.

The report values these items at the code's usual collected value, which counts an insurance share a cosmetic
item would not get; the patient pays the office fee instead, so the difference is small.

## Not in this part

- Financing offers and the membership plan: held for the pilot, built with the first office's financing partner,
  terms and pricing (see STATUS)
- Sleep apnea appliances (D9947): billed to medical insurance with a physician's sleep study, so with the billing
  module in v2
- Botox and fillers: left out until the NY scope of practice for dentists is checked
