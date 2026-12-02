import pytest

from conftest import INVOICES
from invoice_agents.documents.parsers import fix_ocr, heuristic_parse_text, parse_structured, read_text, to_date


@pytest.mark.parametrize("fname, number, vendor, total, n_lines", [
    ("invoice_1001.txt", "INV-1001", "Widgets Inc.", 5000.00, 2),
    ("invoice_1002.txt", "INV-1002", "Gadgets Co.", 15000.00, 1),     # typo-ridden labels
    ("invoice_1003.txt", "INV-1003", "Fraudster LLC", 100000.00, 1),
    ("invoice_1008.txt", "INV-1008", "NoProd Industries", 9900.00, 2),  # e-mail body; From: is an address, not the vendor
    ("invoice_1010.txt", "INV-1010", "Consolidated Materials Group", 7185.00, 4),
    ("invoice_1011.pdf", "INV-1011", "Summit Manufacturing Co.", 3000.00, 2),
    ("invoice_1012.txt", "INV-1012", "QuickShip Distributers", 9975.00, 3),  # OCR artifacts
    ("invoice_1012.pdf", "INV-1012", "QuickShip Distributers", 9975.00, 3),
    ("invoice_1013.pdf", "INV-1013", "Atlas Industrial Supply", 22562.80, 8),
])
def test_heuristic_text_extraction(fname, number, vendor, total, n_lines):
    inv = heuristic_parse_text(read_text(INVOICES / fname))
    assert (inv.invoice_number, inv.vendor, inv.total, len(inv.line_items)) == (number, vendor, total, n_lines)


def test_ocr_repair():
    assert fix_ocr("26-Jan-2O26 $3,500.O0") == "26-Jan-2026 $3,500.00"
    assert fix_ocr("INVOICE Net 30") == "INVOICE Net 30"


def test_unparseable_due_date_is_preserved():
    assert to_date("yesterday") == (None, "yesterday")
    inv = heuristic_parse_text(read_text(INVOICES / "invoice_1003.txt"))
    assert inv.due_date is None and inv.due_date_raw == "yesterday"


def test_rush_order_note_is_split_from_item():
    inv = heuristic_parse_text(read_text(INVOICES / "invoice_1010.txt"))
    rush = inv.line_items[-1]
    assert (rush.item, rush.note, rush.unit_price) == ("WidgetA", "rush order", 300.0)


@pytest.mark.parametrize("fname, total, currency", [
    ("invoice_1004.json", 1890.0, "USD"), ("invoice_1006.csv", 2750.0, "USD"),
    ("invoice_1007.csv", 15525.0, "USD"), ("invoice_1014.xml", 4125.0, "EUR"),
])
def test_structured_formats(fname, total, currency):
    inv = parse_structured(INVOICES / fname)
    assert inv.total == total and inv.currency == currency and inv.line_items


def test_pdf_pages_render_for_vision():
    import base64

    from invoice_agents.documents.parsers import render_pdf_pages
    pages = render_pdf_pages(INVOICES / "invoice_1013.pdf")
    assert len(pages) == 1 and base64.b64decode(pages[0])[:8] == b"\x89PNG\r\n\x1a\n"


def test_grok_client_attaches_images_for_vision():
    from types import SimpleNamespace

    from invoice_agents.llm import GrokLLM
    from invoice_agents.domain.models import Invoice
    sent = []
    llm = GrokLLM.__new__(GrokLLM)
    llm.model, llm.available, llm.calls = "grok-test", True, []
    llm.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: sent.append(kw) or SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content='{"invoice_number": "INV-1", "total": 1}', tool_calls=None))],
        usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1)))))
    out = llm.structured(agent="intake", system="s", user="read it", schema=Invoice, images=["AAAA"])
    parts = sent[0]["messages"][1]["content"]
    assert out.invoice_number == "INV-1" and parts[0]["type"] == "image_url" and parts[-1]["text"] == "read it"
