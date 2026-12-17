from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

SQL_DIR = BASE_DIR / "sql"
TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
STATIC_DIR = Path(__file__).resolve().parent / "static"

DATABASE_URL: str = os.getenv("DATABASE_URL", f"sqlite:///{(BASE_DIR / 'data' / 'expim.db').as_posix()}")
SEED_ON_START: bool = os.getenv("SEED_ON_START", "true").strip().lower() in {"1", "true", "yes"}
