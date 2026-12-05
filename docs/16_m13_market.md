# The office's market

Item 5 of the stage 1 plan: what the area around the office looks like, from free public sources (paid ones are
v4). It describes the office's market; it is never attached to a patient and never a model input (a test checks).

## Sources

| Source | What it gives | Area |
| --- | --- | --- |
| Census ACS 5-year | residents, people who moved in the past year, median income and age, insurance mix | ZIP code (ZCTA), county |
| Census LEHD LODES | jobs located in the ZIP code (daytime workers) | ZIP code, from census blocks |
| CDC PLACES | adults who saw a dentist in the past year | ZIP code |
| HRSA | dental shortage areas designated | county |
| NPI registry (CMS) | dentists and dental practices practicing in the ZIP code, and how many are new this year | ZIP code |
| NYC Open Data, DOB | new building permits in the past year | ZIP code, NYC only |
| MTA | subway stations and lines within half a mile | around the office, NYC only |

Each office config has a `location` (ZIP code, coordinates, county); the demo offices sit in Midtown (10019) and
Flushing (11354), the hidden test offices in the South Bronx, Park Slope and the Upper East Side. Settings are in
`configs/market.json`.

## Running it

`make market` downloads from each source, keeps the raw answers in `outputs/market/<office>/market.json`, and
saves the facts to the office's `market_facts` table. `make market offline=1` rebuilds from the saved answers.
The monthly report then has a "Your market" section. Without `make market` the report leaves it out.

Safeguards:
- Each source is optional. One that fails (site down, offline, renamed field) is listed with the reason; the rest
  still build
- Census variables are renumbered from year to year, so each one's label is checked before use. A variable whose
  label changed is dropped with a warning, never misread
- Only counts are kept from the NPI registry, no names. A dentist counts only where they practice (location
  address), not where their mail goes

## What the report says

Derived numbers and plain-language takeaways, only from what is present:
- New residents a month who see a dentist: people who moved into the ZIP code in the past year / 12 x the area's
  dental visit rate, next to the office's own new patients a month. New movers have no dentist nearby yet
- Jobs per resident: where far more people work than live (Midtown), early, lunch and after-work times fit
- Residents per dentist against about 1,700 nationally (ADA Health Policy Institute: about 60 dentists per
  100,000 people): a crowded market makes keeping patients matter more
- New practices registered in the past year, dental shortage areas in the county, new buildings permitted, the
  insurance mix

Tests run on saved sample answers (`tests/test_market.py`); nothing in the test suite touches the internet.
