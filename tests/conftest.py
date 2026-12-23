import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FIXTURES = Path(__file__).parent / "fixtures"
CONFIG = ROOT / "config" / "watchlist.yaml"


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_excerpt_lookups(monkeypatch):
    """`run` looks up story openings online; tests/test_excerpt.py calls that code with fake pages instead."""
    monkeypatch.setattr("target_news_agent.cli.add_excerpts", lambda items, editions: (0, 0))
    monkeypatch.setattr("target_news_agent.cli.flag_reruns", lambda items, editions: 0)
