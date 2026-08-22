"""Host hardware usage for the consolidated hourly report (STOL-1187).

Reuses stolution-prometheus (already scraping stolution-node-exporter) --
no new polling/scanner code, per [[stolution-reuse-doctrine]]. Returns
None on any failure so the caller can render "unavailable" instead of
crashing the whole report.
"""
import logging
from typing import Optional

import httpx

from app import config

logger = logging.getLogger("caia-hourly-reporter.hardware")


def _query(client: httpx.Client, promql: str) -> Optional[float]:
    try:
        resp = client.get(f"{config.PROMETHEUS_URL}/api/v1/query", params={"query": promql})
        resp.raise_for_status()
        result = resp.json()["data"]["result"]
        if not result:
            return None
        return float(result[0]["value"][1])
    except Exception as exc:  # noqa: BLE001
        logger.warning("prometheus query failed (%r): %s", promql, exc)
        return None


def _fs_bytes(client: httpx.Client, metric: str, mountpoints: list) -> Optional[float]:
    total = 0.0
    any_hit = False
    for mp in mountpoints:
        v = _query(client, f'{metric}{{mountpoint="{mp}"}}')
        if v is not None:
            total += v
            any_hit = True
    return total if any_hit else None


def collect(client: Optional[httpx.Client] = None) -> Optional[dict]:
    owns_client = client is None
    c = client or httpx.Client(timeout=config.HTTP_TIMEOUT_SECONDS)
    try:
        cpu_idle = _query(c, '1 - avg(irate(node_cpu_seconds_total{mode="idle"}[5m]))')
        load1 = _query(c, "node_load1")
        mem_total = _query(c, "node_memory_MemTotal_bytes")
        mem_avail = _query(c, "node_memory_MemAvailable_bytes")
        nvme_total = _fs_bytes(c, "node_filesystem_size_bytes", config.NVME_MOUNTPOINTS)
        nvme_avail = _fs_bytes(c, "node_filesystem_avail_bytes", config.NVME_MOUNTPOINTS)
        hdd_total = _fs_bytes(c, "node_filesystem_size_bytes", config.HDD_MOUNTPOINTS)
        hdd_avail = _fs_bytes(c, "node_filesystem_avail_bytes", config.HDD_MOUNTPOINTS)

        if cpu_idle is None and mem_total is None and nvme_total is None:
            return None

        mem_used = (mem_total - mem_avail) if (mem_total is not None and mem_avail is not None) else None
        nvme_used = (nvme_total - nvme_avail) if (nvme_total is not None and nvme_avail is not None) else None
        hdd_used = (hdd_total - hdd_avail) if (hdd_total is not None and hdd_avail is not None) else None

        return {
            "cpu_pct": (cpu_idle * 100.0) if cpu_idle is not None else None,
            "load1": load1,
            "mem_used_bytes": mem_used,
            "mem_total_bytes": mem_total,
            "nvme_used_bytes": nvme_used,
            "nvme_total_bytes": nvme_total,
            "hdd_used_bytes": hdd_used,
            "hdd_total_bytes": hdd_total,
        }
    finally:
        if owns_client:
            c.close()
