"""Monitor-alert file-drop scanner (2026-08-21 monitor-noise-fix).

Problem: scheduled Cowork monitor tasks (e.g. stolution-monitor-cycle) run
in an environment with no Discord webhook secret, so they can never post
directly. Fix: monitors write findings as JSON files to
`monitor-alerts/<timestamp>.json` on this host; this scanner (running
inside the already-deployed, Vault-fed caia-hourly-reporter container,
which DOES have the Discord webhook) picks them up, decides whether the
finding is novel enough to be worth a human's attention, and forwards it.

Novelty rule (this is the actual noise fix, not just a relay):
  - severity != "alert"                        -> never post, just log+archive
  - severity == "alert" AND no prior state      -> post (first sighting)
  - severity == "alert" AND findings changed
    from the last-forwarded alert               -> post
  - severity == "alert" AND findings identical
    to the last-forwarded alert                 -> skip (repeat noise)

Every file is moved to monitor-alerts/processed/ after being read, which is
also the dedup mechanism: a file that's been moved is never picked up
again, so re-running the scanner (or a slow/overlapping tick) can't
double-post.

Pure code, no LLM ([[code-first-ai-only-for-decisions]]).
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from app import config
from app.discord_client import post_report

logger = logging.getLogger("caia-hourly-reporter.monitor_alerts")

STATE_FILE_NAME = ".last_alert_state.json"


def _dir() -> Path:
    return Path(config.MONITOR_ALERTS_DIR)


def _processed_dir() -> Path:
    d = _dir() / "processed"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _load_last_state() -> dict | None:
    f = _dir() / STATE_FILE_NAME
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text())
    except Exception:  # noqa: BLE001
        return None


def _save_last_state(findings) -> None:
    f = _dir() / STATE_FILE_NAME
    try:
        f.write_text(json.dumps({"findings": findings}))
    except Exception as e:  # noqa: BLE001
        logger.error("failed to persist last alert state: %s", e)


def _format_alert(payload: dict, source_file: str) -> str:
    cycle = payload.get("cycle", "?")
    ts = payload.get("timestamp", "?")
    findings = payload.get("findings", [])
    lines = [f"\U0001F6A8 Stolution monitor alert (cycle {cycle}, {ts})"]
    for f in findings[:10]:
        lines.append(f"- {f}")
    lines.append(f"(source: {source_file})")
    return "\n".join(lines)


def scan_and_forward() -> dict:
    """One scan pass. Returns a small summary dict for logging/testing."""
    d = _dir()
    if not d.exists():
        return {"ok": True, "skipped": "monitor-alerts dir not mounted", "posted": 0}

    files = sorted(
        p for p in d.glob("*.json")
        if p.is_file() and p.name != STATE_FILE_NAME
    )
    if not files:
        return {"ok": True, "posted": 0, "seen": 0}

    last_state = _load_last_state()
    posted = 0
    seen = 0

    for f in files:
        seen += 1
        try:
            payload = json.loads(f.read_text())
        except Exception as e:  # noqa: BLE001
            logger.error("monitor-alert file %s unparseable: %s", f.name, e)
            payload = None

        if payload is not None:
            severity = payload.get("severity", "info")
            findings = payload.get("findings")
            is_novel = last_state is None or last_state.get("findings") != findings
            if severity == "alert" and is_novel:
                ok = post_report(_format_alert(payload, f.name))
                if ok:
                    posted += 1
                _save_last_state(findings)
                last_state = {"findings": findings}
            else:
                logger.info(
                    "monitor-alert %s severity=%s novel=%s -> not forwarded (noise suppressed)",
                    f.name, severity, is_novel,
                )
        # Mark processed regardless of parse/post outcome -> dedup by move.
        try:
            f.rename(_processed_dir() / f.name)
        except Exception as e:  # noqa: BLE001
            logger.error("failed to archive monitor-alert %s: %s", f.name, e)

    return {"ok": True, "posted": posted, "seen": seen}
