# Split-line stock overruns

_revision 1, last edited by human_

A vendor can bill the same SKU on several lines ("volume discount", "replacement", "sample").
Each line may look fine, but the per-SKU total can exceed what we received. Always aggregate by SKU before checking stock.
