"""App configuration from environment / .env."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATA_DIR = Path(os.environ.get("SHOPPING_DATA_DIR", ROOT / "data"))
UPLOADS_DIR = DATA_DIR / "uploads"
DB_PATH = Path(os.environ.get("SHOPPING_DB_PATH", DATA_DIR / "shopping.db"))

APP_USERNAME = (os.environ.get("APP_USERNAME") or "Domus").strip()
APP_PASSWORD = (os.environ.get("APP_PASSWORD") or "1208").strip()

XAI_API_KEY = (os.environ.get("XAI_API_KEY") or "").strip()
XAI_BASE_URL = (os.environ.get("XAI_BASE_URL") or "https://api.x.ai/v1").rstrip("/")
XAI_MODEL = (os.environ.get("XAI_MODEL") or "grok-4.5").strip()

# How early to restock relative to average purchase interval (0.85 = 85% through cycle)
RESTOCK_THRESHOLD = float(os.environ.get("RESTOCK_THRESHOLD") or "0.85")
# Minimum purchases before frequency is trusted
MIN_HISTORY_PURCHASES = int(os.environ.get("MIN_HISTORY_PURCHASES") or "2")
# If only one purchase, restock after this many days
DEFAULT_INTERVAL_DAYS = float(os.environ.get("DEFAULT_INTERVAL_DAYS") or "14")


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
