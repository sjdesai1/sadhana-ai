# Elective and cosmetic work, part 1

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
codes were written out in five places (the planner, the next-best pick, the simulator, the cosmetic model and
messaging.json); now they read the catalog, and a test keeps messaging.json's copy the same. Cosmetic work stays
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

## Not in this part

- Items whose codes are also needed treatment: cosmetic bonding (D2330 to D2335, the same codes as front-tooth
  fillings), tooth-colored replacement of sound old fillings (D2391 to D2394) and crowns (D2740), and gum
  contouring (D4211, also a gum disease code). The product decides what is cosmetic by code today, so these need
  the decision made by the item's reason instead: part 2
- Financing offers and the membership plan: parts 3 and 4
- Sleep apnea appliances (D9947): billed to medical insurance with a physician's sleep study, so with the billing
  module in v2
- Botox and fillers: left out until the NY scope of practice for dentists is checked
