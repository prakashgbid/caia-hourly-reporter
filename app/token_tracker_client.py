"""Client for caia-token-tracker's /spend/hourly (STOL-1102 + STOL-1117).

Pure REST call -- no AI in the loop.
"""
import logging
from typing import Optional

import httpx

from app import config

logger = logging.getLogger("caia-hourly-reporter.token_tracker")


def hourly_spend(client: Optional[httpx.Client] = None) -> dict:
    owns_client = client is None
    c = client or httpx.Client(timeout=config.HTTP_TIMEOUT_SECONDS)
    try:
        resp = c.get(f"{config.TOKEN_TRACKER_URL}/spend/hourly")
        resp.raise_for_status()
        return resp.json()
    except Exception as exc:  # pragma: no cover - dependency-down path
        logger.warning("caia-token-tracker /spend/hourly unreachable: %s", exc)
        return {"window_seconds": 3600, "since_epoch": 0, "breakdown": [], "total_cost_usd": 0.0}
    finally:
        if owns_client:
            c.close()
