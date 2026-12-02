"""Acme AP: baton-passing multi-agent invoice pipeline (CLI).

  python main.py --invoice_path=data/invoices/invoice_1001.txt
  python main.py --invoice_path=data/invoices --reset-db           # the whole inbox
  python main.py --invoice_path=data/invoices/invoice_1003.txt --json

The CLI lives in `invoice_agents/cli/`. The web UI is served by `uvicorn server:app`.
"""
import sys

from invoice_agents.cli.main import main

if __name__ == "__main__":
    sys.exit(main())
