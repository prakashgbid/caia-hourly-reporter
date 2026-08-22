# caia-hourly-reporter

Consolidated hourly Discord reporter for the CAIA platform: Jira
throughput/backlog, GitHub PR lifecycle, hardware utilization, LLM token
spend, and a Friday "Fable quota" utilization section.

Pure API-calls + business logic -- **no LLM calls inside this service**
([[code-first-ai-only-for-decisions]]). An external scheduler (e.g.
[caia-scheduler](https://github.com/prakashgbid/caia-scheduler)) is
expected to call `POST /run` on a cron cadence (top of every hour).

**Status: Alpha.** Extracted from the `caia-platform` monorepo
(`apps/caia-hourly-reporter`). See [CONTRIBUTING.md](CONTRIBUTING.md) for
the alpha contribution policy and the Stable v1.0.0 exit criteria.

## Features

- Hourly Jira backlog + throughput report, posted to Discord.
- GitHub PR lifecycle summary.
- Hardware/host utilization snapshot.
- Per-provider/model LLM token-spend summary (reads from a token-tracker
  service; never calls a paid API itself).
- Friday-afternoon "Fable quota utilization" section (reads a scheduler's
  queue summary; only included on the configured day/hour so the hourly
  cadence doesn't spam it).
- `GET /health` -- liveness probe.
- `GET /metrics` -- Prometheus metrics.
- Stateless and idempotent -- safe to re-trigger.
- Docker image published to GitHub Container Registry on every release.

## Installation

Requires Python 3.11+.

```bash
git clone https://github.com/prakashgbid/caia-hourly-reporter.git
cd caia-hourly-reporter
pip install -e ".[dev]"
```

## Configuration

All configuration is via environment variables (see `app/config.py`):

| Variable | Default | Description |
|---|---|---|
| `JIRA_BASE_URL` | `https://thivaan.atlassian.net` | Jira Cloud base URL. |
| `JIRA_PROJECT_KEY` | `STOL` | Jira project key to report on. |
| `ATLASSIAN_EMAIL` | _(empty)_ | Atlassian account email (Basic auth). |
| `ATLASSIAN_API_TOKEN` | _(empty)_ | Atlassian API token (Basic auth). |
| `TOKEN_TRACKER_URL` | `http://caia-token-tracker:9109` | Token-spend source. |
| `DISCORD_WEBHOOK_URL` | _(empty)_ | Discord webhook to post reports to. |
| `HOURLY_REPORTER_TARGET_PER_HOUR` | `100` | Throughput target used in the report. |
| `MATRIX_VIEW_URL` | `http://matrix-view.stolution.internal/api/matrix/snapshot` | Primary data source. |
| `MATRIX_SNAPSHOT_MAX_AGE_SECONDS` | `3600` | Snapshot staleness threshold before falling back to Jira REST. |
| `SCHEDULER_URL` | `http://caia-scheduler:9150` | Fable queue summary source. |
| `FABLE_SECTION_DOW` | `4` (Friday) | Day-of-week (0=Mon ... 6=Sun) for the Fable section. |
| `FABLE_SECTION_HOUR` | `15` | UTC hour at which the Fable section is included. |
| `GITHUB_TOKEN` | _(empty)_ | For PR-lifecycle lookups. |

## Running

### Local

```bash
uvicorn app.main:app --host 0.0.0.0 --port 9110
```

### Docker

```bash
docker compose -f docker-compose.example.yml up
```

See `docker-compose.example.yml` for a standalone deployment template --
adjust env vars and network names for your own CAIA deployment. Secrets
are never committed to this repo.

## Docker image

Pre-built images are published to GHCR on every GitHub release:

```bash
docker pull ghcr.io/prakashgbid/caia-hourly-reporter:latest
```

## Development / Testing

```bash
pip install -e ".[dev]"
pytest --cov=app --cov-report=term-missing
ruff check app tests
```

## Cross-repo CAIA dependencies

This service can optionally install other extracted CAIA packages via the
`integrations` extra (`pip install -e ".[integrations]"`):
`caia-discord-alert`, `caia-vault-client`, `caia-metrics`, `caia-jira-client`.
They are **not force-wired in yet** -- swapping `app/discord_client.py` and
`app/jira_client.py` to call them is a deliberate follow-up (same
"documented, not silently wired" policy as `caia-scheduler`), to avoid
changing Prometheus metric names or auth behavior without a coordinated
migration.

## License

Apache-2.0. See [LICENSE](LICENSE) for details.
