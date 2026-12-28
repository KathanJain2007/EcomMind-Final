"""Starting work that must not make the person or service that caused it wait.

On Vercel nothing may run once a request is answered, so this asks our own protected address to do the work as a
request of its own, and doesn't wait for the answer. Elsewhere a thread does it. If either fails, the next scheduled
run catches up."""
from __future__ import annotations

import logging
import threading
from typing import Callable, Optional

import httpx

from ..config import settings
from ..integrations.channels import base

log = logging.getLogger("ecommind.background")


def start(path: str, params: Optional[dict], work: Callable[[], object]) -> None:
    if not (settings.cron_secret and settings.public_url.startswith("https://")):
        threading.Thread(target=work, daemon=True).start()
        return
    try:
        with httpx.Client(timeout=httpx.Timeout(5.0, read=0.5), transport=base.transport) as client:
            client.post(f"{settings.public_url}{path}", params=params, headers={"Authorization": f"Bearer {settings.cron_secret}"})
    except httpx.ReadTimeout:
        pass  # it has started, which is all we need to know
    except httpx.HTTPError as e:
        log.warning("couldn't start %s: %s", path, type(e).__name__)
