"""Discord webhook POST -- reuses the existing webhook from STOL-1080.
No AI in the loop: this is a plain HTTP POST of a pre-formatted string.
"""
import logging
from typing import Optional

import httpx

from app import config

logger = logging.getLogger("caia-hourly-reporter.discord")


def post_report(content: str, client: Optional[httpx.Client] = None) -> bool:
    if not config.DISCORD_WEBHOOK_URL:
        logger.warning("DISCORD_WEBHOOK_URL not configured; skipping post. content=%r", content)
        return False
    owns_client = client is None
    c = client or httpx.Client(timeout=config.HTTP_TIMEOUT_SECONDS)
    try:
        resp = c.post(config.DISCORD_WEBHOOK_URL, json={"content": content})
        resp.raise_for_status()
        return True
    except Exception as exc:
        logger.error("Discord webhook post failed: %s", exc)
        return False
    finally:
        if owns_client:
            c.close()
