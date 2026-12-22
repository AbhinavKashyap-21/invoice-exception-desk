# 2026-12-22-heldout-prompt1

Synthetic invoices. See the limits in section 11 of the design document.

| Measure | Result | Target |
|---|---|---|
| Wrong approvals | 0 of 40 | 0 |
| Approved with any misread value | 0 | 0 |
| Header fields, digital | 350 of 350 (100.0%) | 98% |
| Header fields, scans | 348 of 350 (99.4%) | 90% |
| Problems given the right code | 39 of 40 (97.5%) | 90% |
| Clean invoices approved | 30 of 30 (100.0%) | 70% |
| ... digital | 15 of 15 (100.0%) | |
| ... scans | 15 of 15 (100.0%) | |
| Model time, 95th percentile | 52.59 s | 60 s |
| Line rows misread, digital | 0 of 194 | |
| Line rows misread, scans | 0 of 197 | |
| Could not be read | 0 | |

## Cases that did not go as labelled

| Case | Scenario | Kind | Expected | Got | Doubts or misreads |
|---|---|---|---|---|---|
| heldout-031 | no_invoice_number | scan, classic | MISSING_FIELD | LOW_CONFIDENCE, MISSING_FIELD | invoice number |
| heldout-035 | vendor_unknown | scan, modern | VENDOR_NOT_FOUND | LOW_CONFIDENCE, VENDOR_NOT_FOUND | vendor tax id |
| heldout-037 | vendor_twice | scan, unseen | VENDOR_AMBIGUOUS | LOW_CONFIDENCE, VENDOR_AMBIGUOUS | vendor tax id, bank account, line 1 unit price, line 2 unit price |
| heldout-041 | bank_changed | scan, ledger | BANK_CHANGED | BANK_CHANGED, LOW_CONFIDENCE | bank account |
| heldout-045 | duplicate_reformatted | scan, unseen | DUPLICATE_INVOICE | LOW_CONFIDENCE, VENDOR_AMBIGUOUS | number of lines |
| heldout-057 | currency | scan, ledger | CURRENCY_MISMATCH | CURRENCY_MISMATCH, LOW_CONFIDENCE | invoice number |
| heldout-059 | extra_line | scan, modern | LINE_NOT_ON_PO | LINE_NOT_ON_PO, LOW_CONFIDENCE | number of lines |
