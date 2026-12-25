# Rice & Flour Mill ERP

Paddy purchase to rice sale, with yield and by-products. Free, LGPL-3, for Odoo 17, 18, 19 and 20, Community and Enterprise.
Published by [Scidecs](https://www.scidecs.com).

## What it does

| Step | In the app | In Odoo |
|---|---|---|
| Gate | Vehicle, gross and tare weight typed by hand, bags, quality results and deductions, printed slip | Nothing yet for purchases; customers' grain is received in the customer's name |
| Purchase slip | One or more loads, rate, weight and rate cuts, market fee, commission, labour, advances | Purchase order and receipt, then a posted vendor bill. Fee and commission collect on one draft bill per payee |
| Milling batch | Grain lots, outputs from a recipe, water added, recorded loss, yield against a target | One manufacturing order with by-products and cost shares |
| Job milling | Customer's own grain, milling charge per quintal | Stock with an owner, customer invoice |
| CMR register | Paddy received, rice due at the out-turn, rice delivered, balance | Stock with an owner |
| Dispatch | Loaded vehicle weighed out | Delivery order validated with the net weight |

Reports: daily mill register, stock by lot, godown and variety, yield by batch and variety, output and by-product value,
purchase register, farmer and agent balance, gunny bag balance, job and CMR statement.

## Rules worth knowing

- **Balance.** Grain in + water added = outputs + recorded loss. A batch cannot finish otherwise, and the posted stock is
  compared with the batch before it is saved.
- **Physical and payable weight.** Stock receives what was weighed. The seller is paid for the weight after deductions,
  so the cost per quintal in stock is adjusted instead.
- **Rounding.** Net weight at the gate is a whole number of kilograms. Keep mill products in kg.
- **Rates.** Market fee, commission, reference prices and CMR out-turn are entered per season. None is built in and the
  app makes no compliance claim.
- **CMR.** The agency owns main product up to paddy milled x out-turn. Anything above is the mill's. A shortfall is
  delivered from the mill's own stock. By-products stay with the mill.
- **Taxes.** The products from quick set-up carry no tax. Set the right one on each product.

## Roles

- **Gate Operator**: gate slips, weights, quality results and bag entries. No purchase slips or batches.
- **Mill User**: purchase slips, batches, job and CMR orders, dispatch and reports.
- **Mill Manager**: seasons, quality rules, recipes, quick set-up, and loads beyond the rejection limit.

Settling a purchase slip, paying an advance and invoicing milling also need Odoo's *Invoicing* right.

## Limits

No weighbridge or lab device link, no government portal, no drying, parboiling, energy or contractor wage records.
A finished batch or received slip is corrected with Odoo's own adjustments and returns. Not yet run in a working mill,
and not tested on Enterprise.

## Development

The source is in Odoo 19 form. `python3 scripts/make_series.py <17|18|19|20> <folder>` writes the module for one version.
Version differences are in `models/compat.py`. Keep `security/ir.access.csv` (Odoo 20) in step with
`ir.model.access.csv` and `ir_rule_data.xml`.

## Usage reporting and update alerts

The app checks once a day for updates and critical fixes and shows them in *Rice Mill > Updates & Alerts*. The daily report
contains an install ID, the Odoo address, company names and country, Odoo and app versions, user counts,
record counts for this app and an alert contact if you entered one. Never farmers, weights, rates, stock, yields or amounts.
Turn it off on the same screen.
After an install or upgrade from Apps, an administrator is asked once for an email or phone number for update alerts and set-up help. *Skip* sends no contact details and you are not asked again. The daily usage report is separate: see it, or turn it off, in Updates & Alerts.
Each administrator gets one to-do per new version, removed after the upgrade.
