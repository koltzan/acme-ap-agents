# Atlas Industrial Supply

_revision 4, last edited by treasury_

_One dossier per vendor. Agents append what they learn._

### 2026-12-01 05:33 · validator
### 2026-12-01 · validator
First invoice INV-1013 ($22,562.80 USD, 8 lines mixing regular/volume/expedited/replacement/sample for WidgetA/B/GadgetX). Catalog prices but split lines, total_mismatch ($50), exceeds_stock (all items), charged_for_free_goods. Address matches master exactly (500 Commerce Blvd, Detroit, MI 48201). No history.

### 2026-12-01 05:34 · treasury
**INV-1013** (invoice_1013.json): **rejected**, payable $22,562.80. Flags: analyst_unusual_line_item_splitting, charged_for_free_goods, exceeds_stock, total_mismatch.

### 2026-12-01 05:35 · validator
### 2026-12-01 · validator
Duplicate resubmission of INV-1013 with zero changes from the rejected version (same total error, stock exceeds on all items, charges for samples/replacements, mixed line notes). No printed address (consistent with master; no fraud signal). Precedent rejection stands; vendor has not re-issued a corrected invoice.

### 2026-12-01 05:36 · treasury
**INV-1013** (invoice_1013.pdf): **rejected**, payable $22,562.80. Flags: analyst_resubmitted_uncorrected_invoice, charged_for_free_goods, duplicate_invoice, exceeds_stock, total_mismatch.
