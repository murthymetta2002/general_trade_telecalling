"""Central settings. Values come from environment variables (optionally a .env file)."""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

ROOT = Path(__file__).resolve().parent.parent
WORKBOOK_PATH = Path(os.getenv("GTT_WORKBOOK", ROOT / "data" / "Marico_Synthetic_Data.xlsx"))
DB_PATH = Path(os.getenv("GTT_DB_PATH", ROOT / "gtt.db"))
CONFIG_DIR = ROOT / "config"

# Business date of the synthetic snapshot. Days_Since_Last_Order in the data is computed
# from this date and the inventory is dated this day (see docs/DECISIONS.md D-13).
REFERENCE_DATE = date.fromisoformat(os.getenv("GTT_REFERENCE_DATE", "2026-11-20"))

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
LLM_MODEL = os.getenv("GTT_LLM_MODEL", "gemini-3.1-flash-lite")   # D-36: the 2.5 family is closed to new keys
LLM_RPM = float(os.getenv("GTT_LLM_RPM", "0"))                     # requests/minute cap; 0 = off (free tier: 5)
LLM_MAX_RETRY_WAIT = float(os.getenv("GTT_LLM_MAX_RETRY_WAIT", "8"))  # longest server-asked wait before degrading
LLM_PROVIDER = os.getenv("GTT_LLM_PROVIDER", "auto")  # auto | gemini | rules (D-30)
SARVAM_API_KEY = os.getenv("SARVAM_API_KEY")
