"""matrix-view snapshot client (STOL-1118).

Primary data source for the hourly reporter. Replaces the six sequential
Jira JQL round-trips with a single GET against the matrix-view snapshot
endpoint and aggregates matrix_task rows directly. Falls back to Jira REST
(app.jira_client, via report.collect_jira_counts) whenever the snapshot is
unreachable, malformed, empty, or stale (max row timestamp older than
config.MATRIX_SNAPSHOT_MAX_AGE_SECONDS) -- see report.collect_counts.

No AI model is involved anywhere in this module.
"""
import logging
from datetime import datetime
from typing import Optional

import httpx

from app import config

logger = logging.getLogger("caia-hourly-reporter.matrix")

_EXECUTION_STATES = ("claimed", "running", "pr_open")
_DONE_STATE = "done"
_PENDING_STATE = "pending"


def fetch_snapshot(client: Optional[httpx.Client] = None) -> Optional[dict]:
    """GET the matrix-view snapshot. Returns None on any failure (network,
    non-2xx, malformed body) so the caller falls back to Jira REST."""
    owns_client = client is None
    c = client or httpx.Client(timeout=config.HTTP_TIMEOUT_SECONDS)
    try:
        resp = c.get(config.MATRIX_VIEW_URL)
        resp.raise_for_status()
        body = resp.json()
        rows = body.get("rows")
        if not isinstance(rows, list):
            logger.warning("matrix-view snapshot malformed (no 'rows' list)")
            return None
        return body
    except Exception as exc:  # pragma: no cover - network/API-shape fallback path
        logger.warning("matrix-view snapshot fetch failed (%s); will fall back to Jira REST", exc)
        return None
    finally:
        if owns_client:
            c.close()


def _parse_ts(value) -> Optional[float]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def is_fresh(snapshot: dict, now: float, max_age_seconds: float) -> bool:
    """Fresh iff the snapshot has >=1 row and the newest row-level
    timestamp we can find is within max_age_seconds of now. Checks every
    timestamp-shaped field this snapshot version exposes (task_updated_at,
    slot_updated_at) plus heartbeat_at in case a future snapshot version
    adds it per the STOL-1118 spec."""
    rows = snapshot.get("rows") or []
    if not rows:
        return False
    latest = None
    for row in rows:
        for field in ("task_updated_at", "slot_updated_at", "heartbeat_at"):
            ts = _parse_ts(row.get(field))
            if ts is not None and (latest is None or ts > latest):
                latest = ts
    if latest is None:
        return False
    return (now - latest) <= max_age_seconds


def _has_unresolved_parent(row: dict, by_key: dict) -> bool:
    """A pending row is 'dependent' if any key in its parent/hierarchy
    chain is present as another row in this same snapshot with a state
    other than 'done'. This snapshot version does not expose explicit
    dependency edges (the STOL-1118 spec marks those optional/"if
    included"); we derive blocking only from parent fields that ARE
    present (parent_epic_key, parent_initiative_key, hierarchy) -- no
    edges are invented. A parent key not present in the snapshot at all
    means we have no evidence of a live blocker, so it is NOT dependent."""
    candidate_keys = set()
    for field in ("parent_epic_key", "parent_initiative_key"):
        v = row.get(field)
        if v:
            candidate_keys.add(v)
    for h in row.get("hierarchy") or []:
        hk = h.get("key")
        if hk and hk != row.get("ticket_key"):
            candidate_keys.add(hk)
    for key in candidate_keys:
        parent = by_key.get(key)
        if parent is not None and parent.get("state") != _DONE_STATE:
            return True
    return False


def aggregate(snapshot: dict, now: float) -> dict:
    """Aggregate matrix_task rows into the same count shape report.py /
    metrics.py already expect from the Jira path, plus matrix-only
    'currently_active' and a 'source' tag for transparency."""
    rows = snapshot.get("rows") or []
    by_key = {r.get("ticket_key"): r for r in rows if r.get("ticket_key")}

    total_outstanding = 0
    planned = 0
    unplanned = 0
    dependent = 0
    parallel_ready = 0
    closed_last_hour = 0
    currently_active = 0

    for row in rows:
        state = row.get("state")
        if state != _DONE_STATE:
            total_outstanding += 1
        if state in _EXECUTION_STATES:
            planned += 1
        if state == _PENDING_STATE:
            unplanned += 1
            if _has_unresolved_parent(row, by_key):
                dependent += 1
            else:
                parallel_ready += 1
        if state == _DONE_STATE:
            # No explicit resolved_at exposed by this snapshot version;
            # task_updated_at (falling back to slot_updated_at) is the
            # best-effort proxy for "when this ticket resolved".
            ts = _parse_ts(row.get("task_updated_at")) or _parse_ts(row.get("slot_updated_at"))
            if ts is not None and (now - ts) <= 3600:
                closed_last_hour += 1
        if state == "running" and row.get("lease_owner"):
            currently_active += 1

    return {
        "total_outstanding": total_outstanding,
        "planned": planned,
        "unplanned": unplanned,
        "dependent": dependent,
        "parallel_ready": parallel_ready,
        "closed_last_hour": closed_last_hour,
        "currently_active": currently_active,
        "source": "matrix",
    }
