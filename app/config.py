"""Runtime configuration for caia-hourly-reporter (STOL-1117).

Pure API-calls + business-logic reporter -- NO LLM anywhere in this
service. Every value below is env-overridable; nothing here initiates a
paid API call itself ([[cost-signoff-rule]]).
"""
import os


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


# Jira Cloud REST API v3. Auth = Basic(ATLASSIAN_EMAIL:ATLASSIAN_API_TOKEN),
# same credential pair already used by other CAIA services
# (/home/s903/.config/caia/atlassian.env on the host, mounted as env_file).
JIRA_BASE_URL = os.environ.get("JIRA_BASE_URL", "https://thivaan.atlassian.net")
JIRA_PROJECT_KEY = os.environ.get("JIRA_PROJECT_KEY", "STOL")
ATLASSIAN_EMAIL = os.environ.get("ATLASSIAN_EMAIL", "")
ATLASSIAN_API_TOKEN = os.environ.get("ATLASSIAN_API_TOKEN", "")

# caia-token-tracker (STOL-1102) -- per-provider+model spend for the
# trailing hour, added at /spend/hourly for this ticket (STOL-1117).
TOKEN_TRACKER_URL = os.environ.get("TOKEN_TRACKER_URL", "http://caia-token-tracker:9109")

# Discord webhook -- reuse existing (STOL-1080), zero new secrets.
# The shared secret file /home/s903/.stolution-discord.env defines
# DISCORD_WEBHOOK_INFO (env_file-mounted below); DISCORD_WEBHOOK_URL
# is accepted first so this can still be overridden per-deploy.
DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL") or os.environ.get("DISCORD_WEBHOOK_INFO", "")

# Throughput target from the operator's ask (STOL-1117): "I expect at
# least 100 tickets fixed and merged per hour."
TARGET_TICKETS_PER_HOUR = _int("HOURLY_REPORTER_TARGET_PER_HOUR", 100)

HTTP_TIMEOUT_SECONDS = float(os.environ.get("HOURLY_REPORTER_HTTP_TIMEOUT_SECONDS", "20.0"))

# Cron: top of every hour, UTC (APScheduler cron trigger syntax == "0 * * * *").
CRON_MINUTE = os.environ.get("HOURLY_REPORTER_CRON_MINUTE", "0")

# matrix-view snapshot (STOL-1118) -- primary data source. Falls back to
# the Jira REST calls above (app.jira_client) when the snapshot is
# unreachable, malformed, empty, or older than MATRIX_SNAPSHOT_MAX_AGE_SECONDS.
MATRIX_VIEW_URL = os.environ.get(
    "MATRIX_VIEW_URL", "http://matrix-view.stolution.internal/api/matrix/snapshot"
)
MATRIX_SNAPSHOT_MAX_AGE_SECONDS = float(
    os.environ.get("MATRIX_SNAPSHOT_MAX_AGE_SECONDS", "3600")
)

# --- Fable weekly-utilization section ([[fable-credit-utilization]]) ---
# caia-scheduler owns scheduler.fable_task_queue; we only read its summary.
SCHEDULER_URL = os.environ.get("SCHEDULER_URL", "http://caia-scheduler:9150")
# Include the Fable section only on the Friday-afternoon run (UTC), so the
# hourly cadence doesn't spam it. 4 = Friday.
FABLE_SECTION_DOW = _int("FABLE_SECTION_DOW", 4)
FABLE_SECTION_HOUR = _int("FABLE_SECTION_HOUR", 15)
