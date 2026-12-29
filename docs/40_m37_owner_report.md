# The owner's section of the report

Step 5 of the v1 revenue items. A section of the monthly report ("For the owner", `sadhana.practice.owner`,
`configs/owner.json`) with facts for the decisions only the owner makes. Facts and what they are worth, never a
verdict: a plan that pays less can still bring patients the office wants.

## Plans: what each brings in per chair hour

Last 12 months. Each kept visit's chair time goes to the plan that billed most of it; collections are what the plan
and the patient paid. For each plan: patients, chair hours and share, collected, collected per chair hour, against
the office's average. A plan is called out when it collects under 75% of the average per hour and holds at least 3%
of chair time, with what the same hours would bring at the average if other work filled them. This adds chair time
to the fee check's view (what each payer allows against the fee).

## Work referred out

Treatment referred out in the last year, by kind (endodontic, oral surgery, implant, periodontal...), with its value
at the office's fee and after lab and materials, and what keeping it would take: from the same rules the office's
economics use for who can do what (a certification such as implant surgery, a senior dentist, a specialist,
equipment). When someone on staff could do it, it says so ("referred by choice").

## Hygiene hours

How full hygiene ran over the last 90 days (booked time, kept or missed, against open time), how many days out the
first open hygiene hour is, and active patients overdue with nothing booked. Adding hours is suggested when hygiene
ran 90% full or more, or the first open hour is 3 weeks out or more, and the overdue patients likely to book when
asked (about 4 in 10, the funnel's cleaning-due line) would fill them: their visits spread over six months, at most
16 hours a week. Valued at what an hour of hygiene collects less the hygienist's hourly pay, 48 weeks a year.

## The week's layout

How full each column (hygiene, doctor, specialist) ran on each weekday over the last 90 days. Where a weekday runs
90% full or more and another runs 70% or less, hours could move from the empty day to the full one.

## New patients by source

From the referral source the front desk records (the `referrals` table): new patients in the last 12 months by
source; of those first seen 6 to 12 months ago, the share who came back; and what those first seen 12 to 24 months
ago paid in their first year (sources with at least 5 such patients). The owner compares it with what each source
costs.

Not built: what each source costs (ad spend lives outside the practice software) and comparing fees with the local
market (needs paid FAIR Health or ADA data, held for the pilot).
