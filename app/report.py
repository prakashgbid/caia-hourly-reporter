"""Business logic: aggregate every hourly data source into ONE consolidated
Discord message (STOL-1187, supersedes the STOL-1117 Jira-only report).
Pure Python -- no AI model is involved in producing any number or any word
of this report ([[code-first-ai-only-for-decisions]]).

Sources merged here so exactly one Discord message goes out per hour:
  - matrix-view / Jira REST -- ticket throughput + backlog (STOL-1117/1118)
  - caia-token-tracker -- token spend last hour (STOL-1117)
  - Jira -- stories done today + last-5 recently closed (STOL-1187)
  - GitHub REST -- open/merged/closed PRs + open branches, 3 repos (STOL-1187)
  - stolution-prometheus -- host CPU/RAM/NVMe/HDD usage (STOL-1187, replaces
    the standalone caia-machine-scanner "hardware report" fragment)
  - stolution-alertmanager -- active alerts (STOL-1187)
  - caia-scheduler /fable/queue/summary -- Friday-only Fable section (unchanged)
"""
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx

from app import alertmanager_client, config, github_client, hardware, matrix_client
from app.jira_client import jql_count, search_recent
from app.token_tracker_client import hourly_spend

logger = logging.getLogger("caia-hourly-reporter.report")


def _label(provider: str, model: str) -> str:
    m = (model or "").lower()
    if provider == "anthropic":
        if "opus" in m:
            return "Anthropic Opus"
        if "sonnet" in m:
            return "Anthropic Sonnet"
        if "haiku" in m:
            return "Anthropic Haiku"
        if "fable" in m:
            return "Anthropic Fable"
        return f"Anthropic {model}" if model and model != "unknown" else "Anthropic (unknown model)"
    if provider == "openrouter":
        if "free" in m or model in ("", "unknown"):
            return "OpenRouter free"
        return f"OpenRouter {model}"
    return f"{provider}/{model}"


def collect_jira_counts(client: Optional[httpx.Client] = None) -> dict:
    """Six JQLs from the STOL-1117 spec, executed sequentially (reads --
    only writes are serialized per [[subagent-dispatch-hygiene]])."""
    proj = config.JIRA_PROJECT_KEY
    owns_client = client is None
    c = client or httpx.Client(timeout=config.HTTP_TIMEOUT_SECONDS)
    try:
        total_outstanding = jql_count(f'project = {proj} AND statusCategory != Done', c)
        planned = jql_count(
            f'project = {proj} AND status in ("In Progress", "Ready", "In Review")', c
        )
        unplanned = jql_count(
            f'project = {proj} AND status in ("To Do", "Open", "Backlog")', c
        )
        dependent = jql_count(
            f'project = {proj} AND statusCategory != Done AND issueLinkType = "is blocked by"', c
        )
        parallel_ready = total_outstanding - dependent
        closed_last_hour = jql_count(f'project = {proj} AND resolutiondate >= -1h', c)
    finally:
        if owns_client:
            c.close()
    return {
        "total_outstanding": total_outstanding,
        "planned": planned,
        "unplanned": unplanned,
        "dependent": dependent,
        "parallel_ready": parallel_ready,
        "closed_last_hour": closed_last_hour,
        "currently_active": None,  # not derivable from these JQLs; matrix path fills this in
        "source": "jira_fallback",
    }


def collect_counts(now: float, client: httpx.Client) -> dict:
    """STOL-1118: matrix-view snapshot is the primary source. Falls back to
    the six-JQL Jira REST path when the snapshot is unreachable, malformed,
    empty, or stale (older than config.MATRIX_SNAPSHOT_MAX_AGE_SECONDS)."""
    snapshot = matrix_client.fetch_snapshot(client)
    if snapshot is not None and matrix_client.is_fresh(snapshot, now, config.MATRIX_SNAPSHOT_MAX_AGE_SECONDS):
        counts = matrix_client.aggregate(snapshot, now)
        logger.info(
            "hourly report source=matrix rows=%d total_outstanding=%d",
            len(snapshot.get("rows") or []), counts["total_outstanding"],
        )
        return counts

    reason = "unreachable/malformed" if snapshot is None else "empty/stale"
    logger.warning("hourly report source=jira_fallback reason=%s", reason)
    return collect_jira_counts(client)


def _fable_window(now: float) -> bool:
    dt = datetime.fromtimestamp(now, tz=timezone.utc)
    return dt.weekday() == config.FABLE_SECTION_DOW and dt.hour == config.FABLE_SECTION_HOUR


def collect_fable(client: httpx.Client) -> Optional[dict]:
    """Non-fatal: the hourly report must never fail because the Fable
    section is unavailable."""
    try:
        resp = client.get(f"{config.SCHEDULER_URL}/fable/queue/summary")
        resp.raise_for_status()
        return resp.json()
    except Exception as exc:  # noqa: BLE001
        logger.warning("fable summary fetch failed: %s", exc)
        return None


def collect_stories(now: float, client: httpx.Client) -> dict:
    """Stories-specific numbers the operator asked for on top of the
    generic backlog counts: # closed last hour (JQL exactly as specified),
    # done today vs the 2400/day target, and the last 5 with links."""
    proj = config.JIRA_PROJECT_KEY
    dt = datetime.fromtimestamp(now, tz=timezone.utc)
    start_of_day = dt.strftime("%Y-%m-%d 00:00")
    try:
        closed_last_hour = jql_count(f'status = Done AND resolved > -1h AND project = {proj}', client)
    except Exception as exc:  # noqa: BLE001
        logger.warning("stories closed_last_hour query failed: %s", exc)
        closed_last_hour = 0
    try:
        done_today = jql_count(
            f'project = {proj} AND statusCategory = Done AND resolved >= "{start_of_day}"', client
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("stories done_today query failed: %s", exc)
        done_today = 0
    recent = search_recent(
        f'status = Done AND resolved > -1h AND project = {proj} ORDER BY resolved DESC', 5, client
    )
    return {"closed_last_hour": closed_last_hour, "done_today": done_today, "recent": recent}


def collect(now: Optional[float] = None, force_fable: bool = False) -> dict:
    now = now if now is not None else time.time()
    since_iso = (datetime.fromtimestamp(now, tz=timezone.utc) - timedelta(hours=1)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    with httpx.Client(timeout=config.HTTP_TIMEOUT_SECONDS) as c:
        jira = collect_counts(now, c)
        stories = collect_stories(now, c)
        spend = hourly_spend(c)
        hw = hardware.collect(c)
        prs = github_client.collect(since_iso, c)
        alerts = alertmanager_client.collect(c)
        fable = collect_fable(c) if (force_fable or _fable_window(now)) else None
    alerts = _inject_delegation_alert(spend, alerts)
    return {
        "now": now,
        "jira": jira,
        "stories": stories,
        "spend": spend,
        "hardware": hw,
        "prs": prs,
        "alerts": alerts,
        "fable": fable,
    }


# STOL-1174: subagents should be delegating bulk/mechanical work to the
# free-tier OpenRouter models via LiteLLM (tools/or-delegate.sh /
# caia_llm_client). If an hour shows real Anthropic spend but zero
# OpenRouter calls, that is a signal something is delegating incorrectly
# (LiteLLM key resolution failing silently, or a subagent skipping the
# preamble's mandatory delegation step) -- surface it in the Alerts
# section rather than relying on anyone noticing the trend by eye.
DELEGATION_ALERT_ANTHROPIC_USD_THRESHOLD = 1.0


def _inject_delegation_alert(spend: dict, alerts: Optional[list]) -> list:
    breakdown = spend.get("breakdown", [])
    anthropic_total = sum(
        b.get("cost_usd", 0.0) for b in breakdown if b.get("provider") == "anthropic"
    )
    openrouter_calls = sum(
        b.get("calls", 0) for b in breakdown if b.get("provider") == "openrouter"
    )
    result = list(alerts) if alerts else []
    if anthropic_total > DELEGATION_ALERT_ANTHROPIC_USD_THRESHOLD and openrouter_calls == 0:
        result.insert(
            0,
            {
                "severity": "warning",
                "name": "ZeroOpenRouterDelegation",
                "summary": (
                    f"${anthropic_total:.2f} Anthropic spend this hour but 0 OpenRouter "
                    "calls -- check LiteLLM key (Vault secret/stolution/prod/"
                    "litellm-master-key) and subagent-preamble.md compliance"
                ),
            },
        )
        logger.warning(
            "delegation_alert anthropic_usd=%.2f openrouter_calls=0 -- possible "
            "misconfigured or unreachable LiteLLM delegation path",
            anthropic_total,
        )
    return result


def _gb(b: Optional[float]) -> Optional[float]:
    return (b / (1024 ** 3)) if b is not None else None


def _fmt_bytes_pct(used: Optional[float], total: Optional[float], total_label: str) -> str:
    if used is None or total is None or total == 0:
        return f"unavailable (expected ~{total_label})"
    pct = used / total * 100.0
    return f"{_gb(used):,.0f} GB / {_gb(total):,.0f} GB ({pct:.0f}%)"


def format_message(data: dict) -> str:
    now = data["now"]
    jira = data["jira"]
    stories = data["stories"]
    spend = data["spend"]
    hw = data.get("hardware")
    prs = data.get("prs") or {}
    alerts = data.get("alerts")
    ts = datetime.fromtimestamp(now, tz=timezone.utc).strftime("%H:%M UTC")

    closed = jira["closed_last_hour"]
    target = config.TARGET_TICKETS_PER_HOUR
    pct_of_goal = (closed / target * 100) if target else 0.0
    day_target = config.TARGET_STORIES_PER_DAY
    day_pct = (stories["done_today"] / day_target * 100) if day_target else 0.0

    lines = [
        f"\U0001F4CA Hourly report — {ts}",
        "━" * 22,
        "",
        "\U0001F3AF Factory throughput",
        f"  ├ {closed} tickets closed last hour (target {target}/hr = {pct_of_goal:.0f}%)",
        f"  ├ {stories['done_today']} stories done today (target {day_target:,} = {day_pct:.0f}%)",
    ]
    if stories["recent"]:
        recent_str = ", ".join(f"[{r['key']}]({r['url']}) {r['summary'][:40]}" for r in stories["recent"])
        lines.append(f"  └ Recent: {recent_str}")
    else:
        lines.append("  └ Recent: none")

    lines += [
        "",
        f"\U0001F4CB Backlog: {jira['total_outstanding']:,} outstanding",
        f"  ├ {jira['planned']:,} in-execution, {jira['unplanned']:,} unplanned, "
        f"{jira['parallel_ready']:,} parallel-ready, {jira['dependent']:,} dependent",
    ]
    if jira.get("currently_active") is not None:
        lines.append(f"  └ Currently active: {jira['currently_active']:,} (leased + running)")

    pr_totals = prs.get("totals", {})
    lines += [
        "",
        "\U0001F500 Pull requests (all repos)",
        f"  ├ {pr_totals.get('open', 0)} open, {pr_totals.get('merged_last_hour', 0)} merged last hour, "
        f"{pr_totals.get('closed_last_hour', 0)} closed last hour",
        f"  ├ {pr_totals.get('open_branches', 0)} open branches (total)",
    ]
    notable = prs.get("notable_open") or []
    if notable:
        notable_str = ", ".join(f"[PR #{n['number']} {n['repo'].split('/')[-1]}]({n['url']})" for n in notable)
        lines.append(f"  └ Notable open: {notable_str}")
    else:
        lines.append("  └ Notable open: none")

    lines += ["", "\U0001F5A5️ Stolution box"]
    if hw is None:
        lines.append("  └ unavailable (stolution-prometheus unreachable)")
    else:
        cpu_str = f"{hw['cpu_pct']:.0f}%" if hw.get("cpu_pct") is not None else "unavailable"
        load_str = f"{hw['load1']:.2f}" if hw.get("load1") is not None else "?"
        lines += [
            f"  ├ CPU: {cpu_str} (36c/72t, load {load_str})",
            f"  ├ RAM: {_fmt_bytes_pct(hw.get('mem_used_bytes'), hw.get('mem_total_bytes'), '503 GB')}",
            f"  ├ NVMe: {_fmt_bytes_pct(hw.get('nvme_used_bytes'), hw.get('nvme_total_bytes'), '7.1 TB')}",
            f"  └ HDD: {_fmt_bytes_pct(hw.get('hdd_used_bytes'), hw.get('hdd_total_bytes'), '12.7 TB')}",
        ]

    lines += ["", "\U0001F916 Token spend last hour"]
    breakdown = spend.get("breakdown", [])
    anthropic_items = [b for b in breakdown if b.get("provider") == "anthropic"]
    openrouter_items = [b for b in breakdown if b.get("provider") == "openrouter"]
    if anthropic_items:
        total_anthropic = sum(i["cost_usd"] for i in anthropic_items)
        model_bits = ", ".join(f"{_label(i['provider'], i['model']).replace('Anthropic ', '')}: ${i['cost_usd']:.2f}" for i in anthropic_items)
        lines.append(f"  ├ Anthropic: ${total_anthropic:.2f} ({model_bits})")
    else:
        lines.append("  ├ Anthropic: $0.00 (no spend recorded this hour)")
    if openrouter_items:
        calls = sum(i.get("calls", 0) for i in openrouter_items)
        tokens = sum(i.get("tokens_in", 0) + i.get("tokens_out", 0) for i in openrouter_items)
        model_bits = ", ".join(
            f"{(i.get('model') or 'unknown').replace('openrouter-', '').replace('openrouter/', '')}: "
            f"{i.get('calls', 0)} calls"
            for i in sorted(openrouter_items, key=lambda i: i.get("calls", 0), reverse=True)
        )
        lines.append(f"  └ OpenRouter (free): {calls} calls, {tokens:,} tokens ({model_bits})")
    else:
        lines.append("  └ OpenRouter (free): 0 calls, 0 tokens")

    lines += ["", "⚠️ Alerts"]
    if alerts is None:
        lines.append("  └ unavailable (alertmanager unreachable)")
    elif not alerts:
        lines.append("  └ none active")
    else:
        for a in alerts[:5]:
            lines.append(f"  ├ [{a['severity']}] {a['name']}: {a['summary'][:60]}")
        lines[-1] = lines[-1].replace("├", "└", 1) if len(alerts) <= 5 else lines[-1]
        if len(alerts) > 5:
            lines.append(f"  └ (+{len(alerts) - 5} more)")

    if data.get("fable"):
        lines += format_fable_lines(data["fable"])

    return "\n".join(lines)


def format_fable_lines(f: dict) -> list:
    """Friday-only Fable quota-utilization section. Utilization is anchors
    picked up vs. scheduled -- a pragmatic signal, not a rigid quota."""
    lines = [
        "",
        f"\U0001F52E Fable quota — week {f.get('iso_week', '?')}:",
        f"  ├ Utilization: {f.get('picked_or_done_this_week', 0)}/"
        f"{f.get('anchors_scheduled_per_week', 0)} anchor tasks used "
        f"({f.get('utilization_pct', 0)}%)",
    ]
    open_briefs = f.get("open_briefs") or []
    if open_briefs:
        lines.append(f"  ├ Unused briefs waiting ({len(open_briefs)}):")
        for b in open_briefs:
            lines.append(f"  │   • [{b.get('priority')}] {b.get('title')}")
    else:
        lines.append("  ├ No unused briefs — quota being consumed \U0001F44D")
    menu = f.get("makeup_menu") or []
    if menu:
        lines.append("  └ Make-up task menu (tools/fable-prompts/): " + ", ".join(menu))
    else:
        lines.append("  └ Make-up menu unavailable")
    return lines
