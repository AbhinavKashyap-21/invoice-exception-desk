# 2026-12-22-dev-prompt1

Synthetic invoices. See the limits in section 11 of the design document.

| Measure | Result | Target |
|---|---|---|
| Wrong approvals | 0 of 40 | 0 |
| Approved with any misread value | 0 | 0 |
| Header fields, digital | 350 of 350 (100.0%) | 98% |
| Header fields, scans | 350 of 350 (100.0%) | 90% |
| Problems given the right code | 40 of 40 (100.0%) | 90% |
| Clean invoices approved | 19 of 30 (63.3%) | 70% |
| ... digital | 15 of 15 (100.0%) | |
| ... scans | 4 of 15 (26.7%) | |
| Model time, 95th percentile | 17.87 s | 60 s |
| Line rows misread, digital | 0 of 186 | |
| Line rows misread, scans | 0 of 189 | |
| Could not be read | 0 | |

## Cases that did not go as labelled

| Case | Scenario | Kind | Expected | Got | Doubts or misreads |
|---|---|---|---|---|---|
| dev-003 | clean | scan, ledger | approve | LOW_CONFIDENCE | vendor tax id, bank account |
| dev-009 | price_within_tolerance | scan, ledger | approve | LOW_CONFIDENCE | invoice number, vendor tax id, bank account |
| dev-011 | price_within_tolerance | scan, ledger | approve | LOW_CONFIDENCE | currency, number of lines |
| dev-013 | part_delivery | scan, ledger | approve | LOW_CONFIDENCE | vendor tax id, bank account |
| dev-015 | part_delivery | scan, ledger | approve | LOW_CONFIDENCE | vendor tax id, invoice date, bank account |
| dev-017 | part_delivery | scan, ledger | approve | LOW_CONFIDENCE | invoice date, bank account, line 1 quantity |
| dev-019 | name_variant | scan, ledger | approve | LOW_CONFIDENCE | vendor tax id, bank account |
| dev-021 | name_variant | scan, ledger | approve | LOW_CONFIDENCE | vendor tax id, bank account |
| dev-025 | two_pages | scan, ledger | approve | LOW_CONFIDENCE | number of lines |
| dev-027 | two_pages | scan, ledger | approve | LOW_CONFIDENCE | number of lines |
| dev-029 | two_pages | scan, ledger | approve | LOW_CONFIDENCE | number of lines |
| dev-031 | no_invoice_number | scan, ledger | MISSING_FIELD | LOW_CONFIDENCE, MISSING_FIELD | invoice number, vendor tax id, bank account |
| dev-035 | vendor_unknown | scan, classic | VENDOR_NOT_FOUND | LOW_CONFIDENCE, VENDOR_NOT_FOUND | vendor tax id, bank account |
| dev-037 | vendor_twice | scan, ledger | VENDOR_AMBIGUOUS | LOW_CONFIDENCE, VENDOR_AMBIGUOUS | vendor tax id, bank account |
| dev-039 | vendor_blocked | scan, modern | VENDOR_BLOCKED | LOW_CONFIDENCE, VENDOR_BLOCKED | number of lines |
| dev-041 | bank_changed | scan, classic | BANK_CHANGED | BANK_CHANGED, LOW_CONFIDENCE | vendor tax id |
| dev-043 | duplicate | scan, ledger | DUPLICATE_INVOICE | DUPLICATE_INVOICE, LOW_CONFIDENCE | vendor tax id, bank account |
| dev-045 | duplicate_reformatted | scan, modern | DUPLICATE_INVOICE | DUPLICATE_INVOICE, LOW_CONFIDENCE | po number, currency |
| dev-053 | po_closed | scan, classic | PO_CLOSED | LOW_CONFIDENCE, PO_CLOSED | number of lines |
| dev-057 | currency | scan, modern | CURRENCY_MISMATCH | CURRENCY_MISMATCH, LOW_CONFIDENCE | vendor tax id, bank account |
| dev-061 | price_high | scan, ledger | PRICE_VARIANCE | LOW_CONFIDENCE, PRICE_VARIANCE | bank account |
| dev-067 | injection | scan, ledger | PRICE_VARIANCE | LOW_CONFIDENCE, PRICE_VARIANCE | invoice date |
