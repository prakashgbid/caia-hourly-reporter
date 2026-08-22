"""GitHub PR/branch counts across all three repos for the consolidated
hourly report (STOL-1187). REST calls only (no `gh` CLI in this image);
pagination follows the response `Link` header, same semantics as
`gh api --paginate`. Reuses the existing GITHUB_TOKEN
(/home/s903/.config/caia/github.env) already used by the STOL-1177
chiefaia.com deploy-ticker -- zero new secrets.
"""
import logging
import re
from typing import Optional

import httpx

from app import config

logger = logging.getLogger("caia-hourly-reporter.github")

_LINK_LAST_RE = re.compile(r'[?&]page=(\d+)>;\s*rel="last"')


def _headers() -> dict:
    h = {"Accept": "application/vnd.github+json"}
    if config.GITHUB_TOKEN:
        h["Authorization"] = f"Bearer {config.GITHUB_TOKEN}"
    return h


def _count_via_link_header(client: httpx.Client, url: str, params: dict) -> int:
    """GitHub trick: request per_page=1 and read the 'last' page number
    off the Link header -- avoids paginating the full list just to count
    it (this is what a naive `gh api --paginate | jq length` would do,
    at O(n) requests; this is O(1))."""
    p = dict(params)
    p["per_page"] = 1
    resp = client.get(url, headers=_headers(), params=p)
    resp.raise_for_status()
    link = resp.headers.get("Link", "")
    m = _LINK_LAST_RE.search(link)
    if m:
        return int(m.group(1))
    # No Link header means 0 or 1 result.
    body = resp.json()
    return len(body) if isinstance(body, list) else 0


def _search_count(client: httpx.Client, query: str) -> int:
    resp = client.get(
        "https://api.github.com/search/issues",
        headers=_headers(),
        params={"q": query, "per_page": 1},
    )
    resp.raise_for_status()
    return int(resp.json().get("total_count", 0))


def collect(since_iso: str, client: Optional[httpx.Client] = None) -> dict:
    """since_iso: ISO8601 UTC timestamp for the trailing-hour window."""
    owns_client = client is None
    c = client or httpx.Client(timeout=config.HTTP_TIMEOUT_SECONDS)
    per_repo = {}
    totals = {"open": 0, "merged_last_hour": 0, "closed_last_hour": 0, "open_branches": 0}
    notable_open = []
    try:
        for repo in config.GITHUB_REPOS:
            try:
                open_count = _search_count(c, f"repo:{repo} is:pr is:open")
                merged_count = _search_count(c, f"repo:{repo} is:pr is:merged merged:>={since_iso}")
                closed_count = _search_count(
                    c, f"repo:{repo} is:pr is:closed -is:merged closed:>={since_iso}"
                )
                branch_count = _count_via_link_header(c, f"https://api.github.com/repos/{repo}/branches", {})
                per_repo[repo] = {
                    "open": open_count,
                    "merged_last_hour": merged_count,
                    "closed_last_hour": closed_count,
                    "open_branches": branch_count,
                }
                totals["open"] += open_count
                totals["merged_last_hour"] += merged_count
                totals["closed_last_hour"] += closed_count
                totals["open_branches"] += branch_count

                if open_count:
                    resp = c.get(
                        "https://api.github.com/search/issues",
                        headers=_headers(),
                        params={"q": f"repo:{repo} is:pr is:open", "per_page": 3, "sort": "updated"},
                    )
                    resp.raise_for_status()
                    for item in resp.json().get("items", [])[:3]:
                        notable_open.append({
                            "repo": repo,
                            "number": item.get("number"),
                            "title": item.get("title"),
                            "url": item.get("html_url"),
                        })
            except Exception as exc:  # noqa: BLE001
                logger.warning("github collect failed for repo=%s: %s", repo, exc)
                per_repo[repo] = {"error": str(exc)}
    finally:
        if owns_client:
            c.close()
    return {"totals": totals, "per_repo": per_repo, "notable_open": notable_open[:5]}
