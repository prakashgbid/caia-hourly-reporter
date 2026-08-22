"""caia-hourly-reporter -- merged service (STOL-1117 + STOL-1177 + fable queue).

Two concurrent 2026-08-21 workstreams landed on this service and are merged
here deliberately:

1. STOL-1117 (original): hourly Jira backlog + token-spend Discord report.
   caia-scheduler owns the cron and POSTs /run every hour. Now with a
   Friday-afternoon "Fable quota utilization" section fed by caia-scheduler's
   scheduler.fable_task_queue ([[fable-credit-utilization]]).
2. STOL-1177: async notifier ticker (chiefaia.com deploys, STOL-1156 progress,
   Friday Fable quota push). The Fable push now reads REAL data from
   caia-scheduler /fable/queue/summary -- the previously-referenced
   token-tracker /metrics/fable-weekly endpoint does not exist (404).

Pure code; no LLM anywhere in this service ([[code-first-ai-only-for-decisions]]).
"""
import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse

from app import config, metrics, report
from app.discord_client import post_report

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("caia-hourly-reporter")

DISCORD_WEBHOOK_INFO = os.getenv("DISCORD_WEBHOOK_INFO", "")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")

_last_tick = {"epoch": 0.0}
_last_github_run = {"id": None}
_last_stol_1156_comment = {"id": None}
_fable_reported = {"week": None}

HTTP_CLIENT = None


# --------------------------------------------------------------------------
# STOL-1117: hourly Jira backlog + token-spend report (scheduler POSTs /run)
# --------------------------------------------------------------------------
def run_report(force_fable: bool = False) -> dict:
    """One full cycle: collect -> format -> post -> record metrics."""
    now = time.time()
    try:
        data = report.collect(now=now, force_fable=force_fable)
        message = report.format_message(data)
        discord_ok = post_report(message)
        metrics.update_from_data(data, discord_ok, now)
        metrics.RUNS_TOTAL.labels(status="ok" if discord_ok else "discord_failed").inc()
        logger.info("hourly report run complete: discord_ok=%s\n%s", discord_ok, message)
        return {"ok": True, "discord_ok": discord_ok, "message": message, "data": data}
    except Exception as exc:
        logger.exception("hourly report run failed: %s", exc)
        metrics.RUNS_TOTAL.labels(status="error").inc()
        metrics.LAST_RUN_EPOCH.set(now)
        metrics.LAST_RUN_SUCCESS.set(0.0)
        return {"ok": False, "error": str(exc)}


# --------------------------------------------------------------------------
# STOL-1177: async notifier ticker
# --------------------------------------------------------------------------
async def _get_http_client() -> httpx.AsyncClient:
    global HTTP_CLIENT
    if HTTP_CLIENT is None:
        HTTP_CLIENT = httpx.AsyncClient(timeout=30.0)
    return HTTP_CLIENT


async def _send_discord_message(webhook_url: str, message: str, embed: dict = None):
    client = await _get_http_client()
    payload = {"content": message}
    if embed:
        payload["embeds"] = [embed]
    try:
        resp = await client.post(webhook_url, json=payload)
        resp.raise_for_status()
        logger.info(f"Discord message sent: {message[:50]}...")
    except Exception as e:
        logger.error(f"Failed to send Discord message: {e}")


async def _check_chiefaia_deploy():
    """Poll GitHub for chiefaia.com deploy completions (STOL-1177)."""
    if not GITHUB_TOKEN:
        return
    client = await _get_http_client()
    try:
        resp = await client.get(
            "https://api.github.com/repos/prakashgbid/caia/actions/runs",
            params={"event": "push", "status": "completed", "per_page": 5},
            headers={"Authorization": f"Bearer {GITHUB_TOKEN}"},
        )
        resp.raise_for_status()
        runs = resp.json().get("workflow_runs", [])
        for run in runs:
            if "pages" not in run.get("name", "").lower():
                continue
            run_id = run["id"]
            if _last_github_run["id"] == run_id:
                continue
            _last_github_run["id"] = run_id
            sha = run["head_sha"][:7]
            url = run["html_url"]
            await _send_discord_message(
                DISCORD_WEBHOOK_INFO, f"chiefaia.com deployed — commit {sha} at {url}"
            )
            break
    except Exception as e:
        logger.error(f"Failed to check GitHub deploys: {e}")


async def _check_stol_1156_progress():
    """Poll Jira for STOL-1156 updates (STOL-1177). Uses the same Basic-auth
    credential pair as the hourly report (Bearer PATs are not valid on Jira
    Cloud REST -- the original Bearer header 401'd silently)."""
    if not (config.ATLASSIAN_EMAIL and config.ATLASSIAN_API_TOKEN):
        return
    client = await _get_http_client()
    try:
        resp = await client.get(
            f"{config.JIRA_BASE_URL}/rest/api/3/issue/STOL-1156",
            auth=(config.ATLASSIAN_EMAIL, config.ATLASSIAN_API_TOKEN),
        )
        resp.raise_for_status()
        issue = resp.json()
        status = issue["fields"].get("status", {}).get("name", "Unknown")
        comments = issue["fields"].get("comment", {}).get("comments", [])
        if comments:
            latest = comments[-1]
            comment_id = latest.get("id")
            if _last_stol_1156_comment["id"] != comment_id:
                _last_stol_1156_comment["id"] = comment_id
                author = latest.get("author", {}).get("displayName", "Unknown")
                body = str(latest.get("body", ""))[:200]
                await _send_discord_message(
                    DISCORD_WEBHOOK_INFO,
                    f"STOL-1156 update (status: {status})\n**{author}**: {body}",
                )
    except Exception as e:
        logger.error(f"Failed to check STOL-1156: {e}")


def _format_fable_push(summary: dict) -> str:
    """Build the Friday Fable-quota Discord message from the real queue
    summary ([[fable-credit-utilization]])."""
    lines = [
        f"\U0001F52E This week's Fable utilization ({summary.get('iso_week', '?')}): "
        f"{summary.get('picked_or_done_this_week', 0)}/"
        f"{summary.get('anchors_scheduled_per_week', 0)} anchor tasks used "
        f"({summary.get('utilization_pct', 0)}%)."
    ]
    open_briefs = summary.get("open_briefs") or []
    if open_briefs:
        lines.append("Unused briefs waiting in scheduler.fable_task_queue:")
        lines += [f"• [{b.get('priority')}] {b.get('title')}" for b in open_briefs]
    menu = summary.get("makeup_menu") or []
    if menu:
        lines.append("Make-up task menu (tools/fable-prompts/): " + ", ".join(menu))
    lines.append("Don't let the week's Fable credits expire.")
    return "\n".join(lines)


async def _check_friday_fable_quota():
    """Friday-afternoon Fable quota push (STOL-1177, rewired to real data)."""
    now = datetime.now(timezone.utc)
    week_id = f"{now.isocalendar()[0]}-W{now.isocalendar()[1]:02d}"
    if not (now.weekday() == 4 and now.hour >= 16):
        return
    if _fable_reported["week"] == week_id:
        return
    try:
        client = await _get_http_client()
        resp = await client.get(f"{config.SCHEDULER_URL}/fable/queue/summary")
        resp.raise_for_status()
        summary = resp.json()
        await _send_discord_message(DISCORD_WEBHOOK_INFO, _format_fable_push(summary))
        _fable_reported["week"] = week_id
        logger.info("Friday Fable quota report sent: %s%%", summary.get("utilization_pct"))
    except Exception as e:
        logger.error(f"Failed to send Fable quota report: {e}")


async def _ticker():
    while True:
        try:
            _last_tick["epoch"] = time.time()
            await _check_chiefaia_deploy()
            await _check_stol_1156_progress()
            await _check_friday_fable_quota()
        except Exception as e:
            logger.error(f"Ticker error: {e}")
        await asyncio.sleep(3600)


_ticker_task = None


@asynccontextmanager
async def _lifespan(app: FastAPI):
    global _ticker_task
    logger.info(
        "caia-hourly-reporter ready; /run cron owned by caia-scheduler (STOL-1141); "
        "notifier ticker running (STOL-1177)"
    )
    _ticker_task = asyncio.create_task(_ticker())
    yield
    if _ticker_task:
        _ticker_task.cancel()
    if HTTP_CLIENT:
        await HTTP_CLIENT.aclose()


app = FastAPI(title="caia-hourly-reporter", version="0.5.0", lifespan=_lifespan)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "caia-hourly-reporter", "tickets": ["STOL-1117", "STOL-1177"]}


@app.get("/healthz")
async def healthz():
    age = time.time() - _last_tick["epoch"]
    if age > 7200:
        return JSONResponse({"status": "unhealthy", "tick_age": age}, status_code=503)
    return JSONResponse({"status": "healthy", "tick_age": age})


@app.post("/run")
def run(force_fable: bool = False) -> dict:
    """Manual/scheduled trigger for the STOL-1117 hourly report.
    ?force_fable=true appends the Fable section regardless of day/hour."""
    return run_report(force_fable=force_fable)


@app.post("/test/github-deploy")
async def test_github_deploy():
    await _send_discord_message(DISCORD_WEBHOOK_INFO, "chiefaia.com deployed — commit abc1234 (TEST)")
    return {"sent": True}


@app.post("/test/jira-update")
async def test_jira_update():
    await _send_discord_message(
        DISCORD_WEBHOOK_INFO, "STOL-1156 update (status: In Progress)\n**Test User**: This is a test comment"
    )
    return {"sent": True}


@app.post("/test/fable-quota")
async def test_fable_quota():
    """Send the Fable quota report NOW, from real queue data."""
    client = await _get_http_client()
    resp = await client.get(f"{config.SCHEDULER_URL}/fable/queue/summary")
    resp.raise_for_status()
    summary = resp.json()
    await _send_discord_message(DISCORD_WEBHOOK_INFO, _format_fable_push(summary))
    return {"sent": True, "summary": summary}


@app.get("/metrics")
def metrics_endpoint() -> Response:
    body, content_type = metrics.render()
    extra = (
        "# HELP caia_hourly_reporter_last_tick Last notifier tick epoch\n"
        "# TYPE caia_hourly_reporter_last_tick gauge\n"
        f"caia_hourly_reporter_last_tick {_last_tick['epoch']}\n"
    ).encode()
    return Response(content=body + extra, media_type=content_type)
