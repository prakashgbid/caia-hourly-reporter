"""Direct Jira Cloud REST API v3 calls -- no MCP, no LLM (STOL-1117).

Uses the approximate-count endpoint (the non-deprecated, purpose-built
count-only endpoint Atlassian shipped alongside the GET /search
deprecation) with a fallback to classic GET /search?maxResults=0 for
resilience if approximate-count is ever unavailable.
"""
import base64
import logging
from typing import Optional

import httpx

from app import config

logger = logging.getLogger("caia-hourly-reporter.jira")


def _auth_header() -> dict:
    raw = f"{config.ATLASSIAN_EMAIL}:{config.ATLASSIAN_API_TOKEN}".encode()
    b64 = base64.b64encode(raw).decode()
    return {
        "Authorization": f"Basic {b64}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }


def jql_count(jql: str, client: Optional[httpx.Client] = None) -> int:
    """Return the number of issues matching `jql`. Pure REST call, no AI."""
    owns_client = client is None
    c = client or httpx.Client(timeout=config.HTTP_TIMEOUT_SECONDS)
    try:
        resp = c.post(
            f"{config.JIRA_BASE_URL}/rest/api/3/search/approximate-count",
            headers=_auth_header(),
            json={"jql": jql},
        )
        resp.raise_for_status()
        return int(resp.json()["count"])
    except Exception as exc:  # pragma: no cover - network/API-shape fallback path
        logger.warning("approximate-count failed for jql=%r (%s); falling back to /search", jql, exc)
        resp2 = c.get(
            f"{config.JIRA_BASE_URL}/rest/api/3/search",
            headers=_auth_header(),
            params={"jql": jql, "maxResults": 0},
        )
        resp2.raise_for_status()
        return int(resp2.json()["total"])
    finally:
        if owns_client:
            c.close()


def search_recent(jql: str, limit: int, client: Optional[httpx.Client] = None) -> list:
    """Return up to `limit` issues matching `jql`, most-relevant-first, as
    [{"key": ..., "url": ..., "summary": ...}, ...].

    Added during the caia-hourly-reporter OSS extraction: app/report.py
    (collect_stories) has called this function since it was written, but
    jira_client.py never defined it -- a pre-existing bug in the source
    monorepo, uncovered by this extraction's build verification (the
    original tests/ directory was lost before this app could be re-tested;
    see docker-compose.yml provenance note and tests/test_config.py).
    Implemented here using the same auth/client pattern as jql_count();
    recommend porting this fix back to caia-platform/apps/caia-hourly-reporter.
    """
    owns_client = client is None
    c = client or httpx.Client(timeout=config.HTTP_TIMEOUT_SECONDS)
    try:
        resp = c.post(
            f"{config.JIRA_BASE_URL}/rest/api/3/search",
            headers=_auth_header(),
            json={"jql": jql, "maxResults": limit, "fields": ["summary"]},
        )
        resp.raise_for_status()
        issues = resp.json().get("issues", [])
        return [
            {
                "key": issue["key"],
                "url": f"{config.JIRA_BASE_URL}/browse/{issue['key']}",
                "summary": issue.get("fields", {}).get("summary", ""),
            }
            for issue in issues
        ]
    except Exception as exc:  # pragma: no cover - network/API-shape fallback path
        logger.warning("search_recent failed for jql=%r (%s)", jql, exc)
        return []
    finally:
        if owns_client:
            c.close()
