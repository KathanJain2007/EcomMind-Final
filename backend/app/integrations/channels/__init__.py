"""The channels EcomMind can connect to. Meesho and Instagram aren't here: they stay on file import."""
from __future__ import annotations

from typing import Optional

from .base import Adapter
from .amazon import Amazon
from .flipkart import Flipkart
from .shopify import Shopify

ADAPTERS: dict[str, Adapter] = {a.id: a for a in (Shopify(), Amazon(), Flipkart())}


def get(channel: str) -> Optional[Adapter]:
    return ADAPTERS.get(channel)
