# Demo mode part 2: the walkthrough

`make demo` now writes, for each demo office, beside the start page:

- `walkthrough.html`: the order to show the pages in and what to say at each, about ten minutes. Start page
  headline, what patients got, the morning huddle, the weekly digest, the report (where the money came from and
  the funnel, new patients, the owner's section), then the price. Every number is quoted from the office's own
  report.json: the walkthrough adds none. It ends with the questions dentists ask (how the money is measured,
  whether held-back patients miss out, HIPAA, spam, setup, insurance estimates), answered only with what the
  product does today. A page that was not made is left out of the order
- `texts.html`: real text threads from the run, one of each kind (cleaning due, treatment, lab work ready, a new
  patient not back yet, gone 18 months, a balance, a confirmation), one in Spanish and a review request with the
  referral line. Each is the first patient of that kind who replied, a booking first. Every line is what the
  product sent or the simulated patient replied; no names (the product keeps none)

The start page leads with "Start with the walkthrough" and lists the texts page first among the pages.

`make demo-serve` serves the pages at http://127.0.0.1:8001/demo/index.html, on this machine only (a plain file
server bound to localhost, never the app: in a pilot the outputs folder holds real patients' huddle sheets).

Not built: a hosted demo link to send a dentist ahead of a meeting. Pages stay on the laptop the demo runs on.
