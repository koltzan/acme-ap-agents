# unknown_vendor_negative_total

_revision 1, last edited by validator_

_Notable decisions and why they were made. Agents append after hard calls._

### 2026-12-01 05:26 · validator
INV-1009 (2026-01-15): rejected. Blank vendor, negative qty on catalog WidgetA mixed with positive WidgetB, document subtotal/total/line sums all conflict (1000 vs -250). **Precedent**: outright reject unknown-vendor invoices with negative totals or mixed signs; do not contact or approve.
