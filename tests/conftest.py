import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import config, db  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    """Every test gets its own seeded SQLite file and no network."""
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(config, "LIVE_MARKET_FEED", False)
    monkeypatch.setattr(config, "LLM_API_KEY", "")
    db.init_db(config.DB_PATH)
    yield
