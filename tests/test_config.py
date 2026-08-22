"""Smoke tests for caia-hourly-reporter.

The original tests/ directory was lost with the build context before this
extraction (see docker-compose.yml provenance note) and had to be
reconstructed from scratch rather than copied -- documented honestly here
and in the extraction report rather than claiming pre-existing coverage.
"""
import importlib



def test_config_module_imports_with_defaults(monkeypatch):
    for var in [
        "JIRA_BASE_URL", "JIRA_PROJECT_KEY", "ATLASSIAN_EMAIL",
        "ATLASSIAN_API_TOKEN", "TOKEN_TRACKER_URL", "DISCORD_WEBHOOK_URL",
        "DISCORD_WEBHOOK_INFO", "HOURLY_REPORTER_TARGET_PER_HOUR",
        "MATRIX_VIEW_URL", "SCHEDULER_URL",
    ]:
        monkeypatch.delenv(var, raising=False)
    from app import config
    importlib.reload(config)
    assert config.JIRA_BASE_URL == "https://thivaan.atlassian.net"
    assert config.TARGET_TICKETS_PER_HOUR == 100
    assert config.FABLE_SECTION_DOW == 4


def test_config_respects_env_override(monkeypatch):
    monkeypatch.setenv("HOURLY_REPORTER_TARGET_PER_HOUR", "250")
    from app import config
    importlib.reload(config)
    assert config.TARGET_TICKETS_PER_HOUR == 250


def test_main_module_imports():
    """app.main must import cleanly (FastAPI app object exists) -- catches
    accidental hard dependencies on files that didn't make the extraction."""
    from app import main
    assert main.app is not None
