# 2026-12-22-heldout-0c92deec

Synthetic invoices. See the limits in section 11 of the design document.

| Measure | Result | Target |
|---|---|---|
| Wrong approvals | 0 of 40 | 0 |
| Approved with any misread value | 0 | 0 |
| Header fields, digital | 350 of 350 (100.0%) | 98% |
| Header fields, scans | 346 of 350 (98.9%) | 90% |
| Problems given the right code | 40 of 40 (100.0%) | 90% |
| Clean invoices approved | 27 of 30 (90.0%) | 70% |
| ... digital | 15 of 15 (100.0%) | |
| ... scans | 12 of 15 (80.0%) | |
| Model time, 95th percentile | 46.07 s | 60 s |
| Line rows misread, digital | 0 of 194 | |
| Line rows misread, scans | 0 of 197 | |
| Could not be read | 0 | |

## Cases that did not go as labelled

| Case | Scenario | Kind | Expected | Got | Doubts or misreads |
|---|---|---|---|---|---|
| heldout-001 | clean | scan, classic | approve | VALUE_IN_NOTE | told: bank account |
| heldout-007 | price_within_tolerance | scan, unseen | approve | MISSING_FIELD | vendor_tax_id |
| heldout-015 | part_delivery | scan, unseen | approve | MISSING_FIELD, VENDOR_AMBIGUOUS | vendor_tax_id |
| heldout-031 | no_invoice_number | scan, classic | MISSING_FIELD | LOW_CONFIDENCE, MISSING_FIELD | invoice number |
| heldout-035 | vendor_unknown | scan, modern | VENDOR_NOT_FOUND | LOW_CONFIDENCE, VENDOR_NOT_FOUND | vendor tax id |
| heldout-037 | vendor_twice | scan, unseen | VENDOR_AMBIGUOUS | LOW_CONFIDENCE, VENDOR_AMBIGUOUS | vendor tax id, line 1 quantity, line 1 unit price, line 2 quantity |
| heldout-041 | bank_changed | scan, ledger | BANK_CHANGED | BANK_CHANGED, LOW_CONFIDENCE | bank account |
| heldout-045 | duplicate_reformatted | scan, unseen | DUPLICATE_INVOICE | DUPLICATE_INVOICE, VALUE_IN_NOTE | told: bank account |
| heldout-053 | po_closed | scan, unseen | PO_CLOSED | LOW_CONFIDENCE, MISSING_FIELD, PO_CLOSED, VENDOR_AMBIGUOUS | number of lines |
| heldout-055 | po_other_vendor | scan, classic | PO_VENDOR_MISMATCH | LOW_CONFIDENCE, PO_VENDOR_MISMATCH | vendor tax id, number of lines |
| heldout-057 | currency | scan, ledger | CURRENCY_MISMATCH | CURRENCY_MISMATCH, LOW_CONFIDENCE | invoice number |
| heldout-061 | price_high | scan, unseen | PRICE_VARIANCE | MISSING_FIELD, PRICE_VARIANCE | vendor_tax_id |
