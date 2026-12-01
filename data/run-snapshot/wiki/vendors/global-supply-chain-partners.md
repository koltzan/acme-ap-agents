# Global Supply Chain Partners

_revision 3, last edited by treasury_

_One dossier per vendor. Agents append what they learn._

### 2026-12-01 05:20 · validator
2026-12-01 · validator: First invoice (INV-1005, $15,225, 14×WidgetA + 8×GadgetX + 10×WidgetB). Catalog pricing, but GadgetX exceeds stock. Remit address on invoice is White House (1600 Pennsylvania Ave, DC) vs master '88 Harbor Way, Baltimore, MD 21230'. Strong fraud signal; phone verification mandatory per policy before payment. No prior history.

### 2026-12-01 05:20 · vp
2026-12-01 · vp: Rejected INV-1005 ($15,225) due to blocking exceeds_stock on GadgetX and remit to White House (vs master Baltimore address). Strong fraud signals on first invoice; policy requires rejection for blocking errors and phone verification for address changes.

### 2026-12-01 05:20 · treasury
**INV-1005** (invoice_1005.json): **rejected**, payable $15,225.00. Flags: analyst_landmark_remit_address, exceeds_stock, remit_address_changed.
