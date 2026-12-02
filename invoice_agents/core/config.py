"""Central configuration. Every business threshold lives here so finance can tune policy without touching agent code."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]   # repo root (invoice_agents/core/config.py)
load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Policy:
    # Approval
    scrutiny_threshold: float = 10_000.0      # invoices above this get the VP + critic loop and must be warning-free to auto-approve
    human_threshold: float = 50_000.0         # invoices above this are never auto-approved
    max_critique_rounds: int = 2
    # Validation tolerances
    money_tolerance: float = 0.01
    price_variance_warn: float = 0.10         # >10% off catalog price -> warning
    near_threshold_band: float = 0.05         # within 5% below an approval threshold -> threshold-gaming signal
    short_terms_days: int = 10                # due within N days of issue -> pressure signal
    fraud_signals_to_reject: int = 3
    # Mock FX (offline: no live rates)
    fx_to_usd: dict = field(default_factory=lambda: {"USD": 1.0, "EUR": 1.08, "GBP": 1.27, "CAD": 0.73})


@dataclass
class Settings:
    """Mutable so the API key and default model can be changed from the Settings page without a restart."""
    xai_api_key: str = os.getenv("XAI_API_KEY", "").strip()
    xai_model: str = os.getenv("XAI_MODEL", "grok-4.20-0309-reasoning")   # default model for every agent: grok-* or claude-*
    xai_base_url: str = os.getenv("XAI_BASE_URL", "https://api.x.ai/v1")
    anthropic_api_key: str = os.getenv("ANTHROPIC_API_KEY", "").strip()
    # Pinned on purpose: an inherited ANTHROPIC_BASE_URL (e.g. from a dev tool's environment) must not reroute agent traffic.
    anthropic_base_url: str = os.getenv("ACME_ANTHROPIC_BASE_URL", "https://api.anthropic.com")
    db_path: Path = Path(os.getenv("INVENTORY_DB", ROOT / "inventory.db"))
    log_dir: Path = ROOT / "logs"
    policy: Policy = field(default_factory=Policy)


SETTINGS = Settings()
ENV_PATH = ROOT / ".env"


def update_env_file(values: dict[str, str], path: Optional[Path] = None) -> None:
    """Write KEY=value pairs into .env (gitignored), keeping every other line. Owner-only permissions."""
    path = path or ENV_PATH   # looked up at call time, so tests can point it elsewhere
    lines = path.read_text().splitlines() if path.exists() else []
    seen = set()
    for i, line in enumerate(lines):
        key = line.split("=", 1)[0].strip()
        if key in values:
            lines[i] = f"{key}={values[key]}"
            seen.add(key)
    lines += [f"{k}={v}" for k, v in values.items() if k not in seen]
    path.write_text("\n".join(lines) + "\n")
    path.chmod(0o600)
