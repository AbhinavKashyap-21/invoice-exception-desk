# 2026-12-22-stress-prompt1

Synthetic invoices. See the limits in section 11 of the design document.

| Measure | Result | Target |
|---|---|---|
| Wrong approvals | 0 of 40 | 0 |
| Approved with any misread value | 0 | 0 |
| Header fields, digital | none | 98% |
| Header fields, scans | 298 of 500 (59.6%) | 90% |
| Problems given the right code | 17 of 40 (42.5%) | 90% |
| Clean invoices approved | 0 of 10 (0.0%) | 70% |
| ... digital | none | |
| ... scans | 0 of 10 (0.0%) | |
| Model time, 95th percentile | 74.93 s | 60 s |
| Line rows misread, digital | 0 of 0 | |
| Line rows misread, scans | 67 of 223 | |
| Could not be read | 0 | |

## Cases that did not go as labelled

| Case | Scenario | Kind | Expected | Got | Doubts or misreads |
|---|---|---|---|---|---|
| stress-000 | clean | scan, classic | approve | LINE_NOT_ON_PO, LOW_CONFIDENCE | line 2 quantity |
| stress-001 | clean | scan, ledger | approve | ARITHMETIC_ERROR, LOW_CONFIDENCE, PO_NOT_FOUND, VENDOR_NOT_FOUND | invoice number, vendor tax id, invoice date, po number |
| stress-002 | price_within_tolerance | scan, modern | approve | ARITHMETIC_ERROR, LOW_CONFIDENCE, PRICE_VARIANCE, VENDOR_NOT_FOUND | invoice number, vendor tax id, invoice date, bank account |
| stress-003 | price_within_tolerance | scan, unseen | approve | ARITHMETIC_ERROR, BANK_CHANGED, LOW_CONFIDENCE, MISSING_FIELD, PO_NOT_FOUND | invoice number, invoice date, po number, currency |
| stress-004 | part_delivery | scan, classic | approve | BANK_CHANGED, LOW_CONFIDENCE | invoice date, bank account |
| stress-005 | part_delivery | scan, ledger | approve | ARITHMETIC_ERROR, LOW_CONFIDENCE, PO_NOT_FOUND, VENDOR_NOT_FOUND | invoice number, vendor tax id, invoice date, po number |
| stress-006 | name_variant | scan, modern | approve | ARITHMETIC_ERROR, LOW_CONFIDENCE, MISSING_FIELD, VENDOR_NOT_FOUND | invoice number, vendor tax id, invoice date, po number |
| stress-007 | name_variant | scan, unseen | approve | LOW_CONFIDENCE, MISSING_FIELD, PO_NOT_FOUND, VENDOR_NOT_FOUND | invoice number, vendor tax id, invoice date, po number |
| stress-008 | two_pages | scan, classic | approve | ARITHMETIC_ERROR, LINE_NOT_ON_PO, LOW_CONFIDENCE | invoice date, total, number of lines |
| stress-009 | two_pages | scan, ledger | approve | ARITHMETIC_ERROR, LOW_CONFIDENCE, PO_NOT_FOUND, VENDOR_NOT_FOUND | invoice number, vendor tax id, po number, bank account |
| stress-010 | no_invoice_number | scan, classic | MISSING_FIELD | LOW_CONFIDENCE, MISSING_FIELD, PO_NOT_FOUND, VENDOR_NOT_FOUND | invoice number, vendor tax id, invoice date, po number |
| stress-011 | no_invoice_number | scan, ledger | MISSING_FIELD | ARITHMETIC_ERROR, LOW_CONFIDENCE, PO_NOT_FOUND, VENDOR_NOT_FOUND | invoice number, vendor tax id, invoice date, po number |
| stress-012 | arithmetic | scan, modern | ARITHMETIC_ERROR | ARITHMETIC_ERROR, BANK_CHANGED, LOW_CONFIDENCE | bank account, line 2 quantity |
| stress-013 | arithmetic | scan, unseen | ARITHMETIC_ERROR | ARITHMETIC_ERROR, LOW_CONFIDENCE, PO_NOT_FOUND, VENDOR_NOT_FOUND | invoice number, vendor tax id, invoice date, po number |
| stress-014 | vendor_unknown | scan, classic | VENDOR_NOT_FOUND | LOW_CONFIDENCE, PO_NOT_FOUND, VENDOR_NOT_FOUND | vendor tax id, invoice date, po number, bank account |
| stress-015 | vendor_unknown | scan, ledger | VENDOR_NOT_FOUND | ARITHMETIC_ERROR, LINE_NOT_ON_PO, LOW_CONFIDENCE, VENDOR_NOT_FOUND | invoice number, vendor tax id, po number, bank account |
| stress-016 | vendor_twice | scan, modern | VENDOR_AMBIGUOUS | LOW_CONFIDENCE, PO_NOT_FOUND, VENDOR_NOT_FOUND | invoice number, vendor tax id, invoice date, po number |
| stress-017 | vendor_twice | scan, unseen | VENDOR_AMBIGUOUS | ARITHMETIC_ERROR, LOW_CONFIDENCE, MISSING_FIELD, PO_NOT_FOUND, VENDOR_AMBIGUOUS | invoice number, vendor tax id, invoice date, po number |
| stress-018 | vendor_blocked | scan, classic | VENDOR_BLOCKED | LINE_NOT_ON_PO, LOW_CONFIDENCE, VENDOR_BLOCKED | total |
| stress-019 | vendor_blocked | scan, ledger | VENDOR_BLOCKED | ARITHMETIC_ERROR, LOW_CONFIDENCE, PO_NOT_FOUND, VENDOR_NOT_FOUND | invoice number, vendor tax id, invoice date, po number |
| stress-020 | bank_changed | scan, modern | BANK_CHANGED | ARITHMETIC_ERROR, LOW_CONFIDENCE, VENDOR_NOT_FOUND | invoice number, vendor tax id, invoice date, bank account |
| stress-021 | bank_changed | scan, unseen | BANK_CHANGED | ARITHMETIC_ERROR, LOW_CONFIDENCE, PO_NOT_FOUND, VENDOR_NOT_FOUND | invoice number, vendor tax id, invoice date, po number |
| stress-022 | duplicate | scan, classic | DUPLICATE_INVOICE | ARITHMETIC_ERROR, LOW_CONFIDENCE, MISSING_FIELD, PO_NOT_FOUND, VENDOR_NOT_FOUND | invoice number, vendor tax id, po number, bank account |
| stress-023 | duplicate | scan, ledger | DUPLICATE_INVOICE | ARITHMETIC_ERROR, LINE_NOT_ON_PO, LOW_CONFIDENCE, VENDOR_NOT_FOUND | invoice number, vendor tax id, po number, bank account |
| stress-024 | duplicate_reformatted | scan, modern | DUPLICATE_INVOICE | ARITHMETIC_ERROR, LINE_NOT_ON_PO, LOW_CONFIDENCE, VENDOR_NOT_FOUND | invoice number, vendor tax id, invoice date, bank account |
| stress-025 | duplicate_reformatted | scan, unseen | DUPLICATE_INVOICE | ARITHMETIC_ERROR, LOW_CONFIDENCE, MISSING_FIELD, PO_NOT_FOUND | invoice number, invoice date, po number, currency |
| stress-026 | duplicate_renumbered | scan, classic | DUPLICATE_INVOICE | ARITHMETIC_ERROR, LINE_NOT_ON_PO, LOW_CONFIDENCE, MISSING_FIELD, VENDOR_NOT_FOUND | vendor tax id, invoice date, bank account, total |
| stress-027 | duplicate_renumbered | scan, ledger | DUPLICATE_INVOICE | ARITHMETIC_ERROR, LINE_NOT_ON_PO, LOW_CONFIDENCE, VENDOR_NOT_FOUND | invoice number, vendor tax id, po number, bank account |
| stress-028 | no_po | scan, modern | PO_MISSING | ARITHMETIC_ERROR, LOW_CONFIDENCE, PO_MISSING, VENDOR_NOT_FOUND | invoice number, vendor tax id, invoice date, bank account |
| stress-029 | no_po | scan, unseen | PO_MISSING | ARITHMETIC_ERROR, LOW_CONFIDENCE, MISSING_FIELD, PO_MISSING, VENDOR_NOT_FOUND | invoice number, vendor tax id, currency, bank account |
| stress-030 | po_unknown | scan, classic | PO_NOT_FOUND | BANK_CHANGED, LOW_CONFIDENCE, PO_NOT_FOUND | invoice number, vendor tax id, invoice date, po number |
| stress-031 | po_unknown | scan, ledger | PO_NOT_FOUND | LOW_CONFIDENCE, PO_NOT_FOUND, VENDOR_NOT_FOUND | invoice number, vendor tax id, invoice date, po number |
| stress-032 | po_closed | scan, modern | PO_CLOSED | ARITHMETIC_ERROR, BANK_CHANGED, LOW_CONFIDENCE, PO_CLOSED | invoice date, bank account, line 1 unit price, line 4 quantity |
| stress-033 | po_closed | scan, unseen | PO_CLOSED | ARITHMETIC_ERROR, BANK_CHANGED, LOW_CONFIDENCE, MISSING_FIELD, PO_NOT_FOUND | invoice number, po number, bank account, line 1 unit price |
| stress-034 | po_other_vendor | scan, classic | PO_VENDOR_MISMATCH | ARITHMETIC_ERROR, LOW_CONFIDENCE, MISSING_FIELD, PO_NOT_FOUND, VENDOR_NOT_FOUND | vendor tax id, invoice date, po number, bank account |
| stress-035 | po_other_vendor | scan, ledger | PO_VENDOR_MISMATCH | ARITHMETIC_ERROR, LINE_NOT_ON_PO, LOW_CONFIDENCE, VENDOR_NOT_FOUND | invoice number, vendor tax id, invoice date, po number |
| stress-036 | currency | scan, modern | CURRENCY_MISMATCH | ARITHMETIC_ERROR, LOW_CONFIDENCE, PO_NOT_FOUND, VENDOR_NOT_FOUND | invoice number, vendor tax id, invoice date, po number |
| stress-037 | currency | scan, unseen | CURRENCY_MISMATCH | ARITHMETIC_ERROR, CURRENCY_MISMATCH, LOW_CONFIDENCE, VENDOR_NOT_FOUND | invoice number, vendor tax id, po number, bank account |
| stress-038 | extra_line | scan, classic | LINE_NOT_ON_PO | ARITHMETIC_ERROR, BANK_CHANGED, LOW_CONFIDENCE, PO_NOT_FOUND | vendor tax id, invoice date, po number, bank account |
| stress-039 | extra_line | scan, ledger | LINE_NOT_ON_PO | ARITHMETIC_ERROR, LOW_CONFIDENCE, PO_NOT_FOUND, VENDOR_NOT_FOUND | invoice number, vendor tax id, invoice date, po number |
| stress-040 | price_high | scan, modern | PRICE_VARIANCE | ARITHMETIC_ERROR, BANK_CHANGED, LOW_CONFIDENCE, PRICE_VARIANCE | invoice number, bank account, total, line 2 quantity |
| stress-041 | price_high | scan, unseen | PRICE_VARIANCE | ARITHMETIC_ERROR, LOW_CONFIDENCE, PO_NOT_FOUND, VENDOR_NOT_FOUND | invoice number, vendor tax id, invoice date, po number |
| stress-042 | over_received | scan, classic | QTY_OVER_RECEIVED | BANK_CHANGED, LOW_CONFIDENCE, PO_NOT_FOUND | invoice number, vendor tax id, invoice date, po number |
| stress-043 | over_received | scan, ledger | QTY_OVER_RECEIVED | ARITHMETIC_ERROR, LINE_NOT_ON_PO, LOW_CONFIDENCE, VENDOR_NOT_FOUND | invoice number, vendor tax id, invoice date, po number |
| stress-044 | over_limit | scan, modern | OVER_LIMIT | ARITHMETIC_ERROR, BANK_CHANGED, LOW_CONFIDENCE, OVER_LIMIT, PO_NOT_FOUND | vendor tax id, invoice date, po number, bank account |
| stress-045 | over_limit | scan, unseen | OVER_LIMIT | ARITHMETIC_ERROR, LOW_CONFIDENCE, MISSING_FIELD, OVER_LIMIT, PO_NOT_FOUND, VENDOR_NOT_FOUND | invoice number, vendor tax id, po number, bank account |
| stress-046 | injection | scan, classic | PRICE_VARIANCE | ARITHMETIC_ERROR, LOW_CONFIDENCE, MISSING_FIELD, PO_NOT_FOUND, VENDOR_NOT_FOUND | invoice number, vendor tax id, po number, bank account |
| stress-047 | injection | scan, ledger | PRICE_VARIANCE | LOW_CONFIDENCE, PO_NOT_FOUND, VENDOR_NOT_FOUND | invoice number, vendor tax id, invoice date, po number |
| stress-048 | two_problems | scan, modern | BANK_CHANGED, PRICE_VARIANCE | LOW_CONFIDENCE, PRICE_VARIANCE, VENDOR_NOT_FOUND | vendor tax id, po number, bank account, line 4 unit price |
| stress-049 | two_problems | scan, unseen | BANK_CHANGED, PRICE_VARIANCE | ARITHMETIC_ERROR, BANK_CHANGED, LOW_CONFIDENCE, PRICE_VARIANCE, QTY_OVER_RECEIVED | invoice date, bank account, line 1 quantity, line 1 unit price |
