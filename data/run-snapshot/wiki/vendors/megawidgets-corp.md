# MegaWidgets Corp

_revision 3, last edited by treasury_

_One dossier per vendor. Agents append what they learn._

### 2026-12-01 05:22 · validator
2026-12-01 · validator: First invoice INV-1007 ($15,525). Approved in master (no address). Lines at catalog prices but total misstated on document (sums to 15,635); exceeds stock on WidgetA (20>15) and WidgetB (15>10). No remit address printed, no other risks or history. Passed to VP.

### 2026-12-01 05:22 · vp
2026-12-01 · vp: Rejected INV-1007 ($15,525) for blocking total_mismatch (off by $110 on document) and exceeds_stock (WidgetA 20>15, WidgetB 15>10). First invoice from approved vendor with no address/remit issues. Hard policy requires rejection for vendor to correct and re-issue; aligns with precedents on INV-1005/INV-1002. No fraud signals but blocking controls control.

### 2026-12-01 05:22 · treasury
**INV-1007** (invoice_1007.csv): **rejected**, payable $15,525.00. Flags: analyst_first_invoice_stock_exceed, analyst_printed_total_misstated, exceeds_stock, total_mismatch.
