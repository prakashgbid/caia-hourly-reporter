"""Active-alert list from stolution-alertmanager for the consolidated
report's Alerts section (STOL-1187). Reuses the existing self-healer /
alertmanager stack ([[orchestrator-stack-ratified]]) -- no new alerting
system. Non-fatal: returns None on any failure.
"""
import logging
from typing import Optional

import httpx

from app import config

logger = logging.getLogger("caia-hourly-reporter.alertmanager")


def collect(client: Optional[httpx.Client] = None) -> Optional[list]:
    owns_client = client is None
    c = client or httpx.Client(timeout=config.HTTP_TIMEOUT_SECONDS)
    try:
        resp = c.get(f"{config.ALERTMANAGER_URL}/api/v2/alerts", params={"active": "true"})
        resp.raise_for_status()
        alerts = resp.json()
        out = []
        for a in alerts:
            labels = a.get("labels", {})
            out.append({
                "name": labels.get("alertname", "unknown"),
                "severity": labels.get("severity", "unknown"),
                "summary": (a.get("annotations", {}) or {}).get("summary", ""),
            })
        return out
    except Exception as exc:  # noqa: BLE001
        logger.warning("alertmanager /api/v2/alerts unreachable: %s", exc)
        return None
    finally:
        if owns_client:
            c.close()
