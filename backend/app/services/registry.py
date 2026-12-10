"""The agent registry: one JSON file (app/data/agents.json) lists EcomMind's agents.

The backend seeds the service-agent table and prices calls from it; the frontend
imports the same file for the landing page, Overview and Agent Marketplace, so
the names, counts and prices can't drift apart."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

PATH = Path(__file__).resolve().parent.parent / "data" / "agents.json"


@lru_cache(maxsize=1)
def _load() -> dict:
    return json.loads(PATH.read_text(encoding="utf-8"))


def core_agent() -> dict:
    return _load()["core"]


def service_agents() -> list[dict]:
    return _load()["specialists"]


def seed_rows() -> list[dict]:
    """Rows for the service_agents table."""
    return [dict(id=a["id"], name=a["name"], type=a["type"], operation=a["operation"], price_per_call=a["pricePerCall"],
                 unit=a["unit"], latency=a["latency"], icon=a["icon"], capabilities=list(a["capabilities"]),
                 description=a["description"]) for a in service_agents()]
