"""Prometheus metrics for caia-hourly-reporter (STOL-1117 / STOL-1118)."""
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, generate_latest

TICKETS_OUTSTANDING = Gauge("caia_hourly_report_tickets_outstanding", "Total outstanding STOL tickets")
TICKETS_PLANNED = Gauge("caia_hourly_report_tickets_planned", "Planned (in execution list) tickets")
TICKETS_UNPLANNED = Gauge("caia_hourly_report_tickets_unplanned", "Unplanned (backlog) tickets")
TICKETS_PARALLEL_READY = Gauge("caia_hourly_report_tickets_parallel_ready", "Tickets ready for parallel execution")
TICKETS_DEPENDENT = Gauge("caia_hourly_report_tickets_dependent", "Tickets blocked by another ticket")
TICKETS_CLOSED_LAST_HOUR = Gauge("caia_hourly_report_tickets_closed_last_hour", "Tickets resolved in the trailing hour")
TOKEN_COST_USD_LAST_HOUR = Gauge("caia_hourly_report_token_cost_usd_last_hour", "Total token spend (USD) in the trailing hour")

RUNS_TOTAL = Counter("caia_hourly_report_runs_total", "Total hourly report runs", ["status"])
DISCORD_POST_FAILURES_TOTAL = Counter("caia_hourly_report_discord_post_failures_total", "Discord webhook POST failures")
LAST_RUN_EPOCH = Gauge("caia_hourly_report_last_run_epoch", "Unix epoch of the last completed run")
LAST_RUN_SUCCESS = Gauge("caia_hourly_report_last_run_success", "1 if the last run completed and posted successfully, else 0")
REPORT_SOURCE_IS_MATRIX = Gauge(
    "caia_hourly_report_source_is_matrix",
    "1 if the last run was sourced from the matrix-view snapshot (primary), "
    "0 if it fell back to Jira REST (STOL-1118)",
)


def update_from_data(data: dict, discord_ok: bool, now: float) -> None:
    jira = data["jira"]
    spend = data["spend"]
    TICKETS_OUTSTANDING.set(jira["total_outstanding"])
    TICKETS_PLANNED.set(jira["planned"])
    TICKETS_UNPLANNED.set(jira["unplanned"])
    TICKETS_PARALLEL_READY.set(jira["parallel_ready"])
    TICKETS_DEPENDENT.set(jira["dependent"])
    TICKETS_CLOSED_LAST_HOUR.set(jira["closed_last_hour"])
    TOKEN_COST_USD_LAST_HOUR.set(spend.get("total_cost_usd", 0.0))
    LAST_RUN_EPOCH.set(now)
    LAST_RUN_SUCCESS.set(1.0 if discord_ok else 0.0)
    REPORT_SOURCE_IS_MATRIX.set(1.0 if jira.get("source") == "matrix" else 0.0)
    if not discord_ok:
        DISCORD_POST_FAILURES_TOTAL.inc()


def render() -> tuple:
    return generate_latest(), CONTENT_TYPE_LATEST
