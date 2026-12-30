import json

import pytest

from flowforge_api.config import ApiSettings
from flowforge_shared.config import load_settings
from flowforge_shared.logging import configure_logging

VALID = {
    "POSTGRES_HOST": "db",
    "POSTGRES_USER": "user",
    "POSTGRES_PASSWORD": "p@ss/w:rd",
    "POSTGRES_DB": "flowforge",
    "REDIS_HOST": "cache",
    "REDIS_PASSWORD": "p@ss",
    "API_AUTH_SECRET": "s" * 32,
}


@pytest.fixture(autouse=True)
def environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ApiSettings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    for name, value in VALID.items():
        monkeypatch.setenv(name, value)


def test_reads_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000, https://app.example.com")
    settings = load_settings(ApiSettings)
    assert settings.cors_origins == ("http://localhost:3000", "https://app.example.com")
    assert settings.database_url.password == "p@ss/w:rd"
    assert "p%40ss%2Fw%3Ard@db:5432/flowforge" in settings.database_url.render_as_string(False)
    assert "p@ss" not in repr(settings)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("POSTGRES_PORT", "70000"),
        ("POSTGRES_PASSWORD", ""),
        ("LOG_LEVEL", "LOUD"),
        ("ENVIRONMENT", "prod"),
        ("CORS_ORIGINS", "*"),
        ("CORS_ORIGINS", "http://localhost:3000/"),
        ("DEPENDENCY_TIMEOUT_SECONDS", "0"),
    ],
)
def test_rejects_invalid_values(
    name: str,
    value: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv(name, value)
    configure_logging()
    with pytest.raises(SystemExit) as stopped:
        load_settings(ApiSettings)
    assert stopped.value.code == 1
    (problem,) = json.loads(capsys.readouterr().out)["problems"]
    assert problem.startswith(f"{name}: ")


def test_rejects_a_missing_value_without_leaking_others(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("POSTGRES_HOST")
    configure_logging()
    with pytest.raises(SystemExit):
        load_settings(ApiSettings)
    output = capsys.readouterr().out
    assert "POSTGRES_HOST" in output
    assert "p@ss" not in output


def test_refuses_example_passwords_in_production(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("REDIS_PASSWORD", "flowforge_dev_only")
    assert load_settings(ApiSettings).environment == "development"
    monkeypatch.setenv("ENVIRONMENT", "production")
    configure_logging()
    with pytest.raises(SystemExit):
        load_settings(ApiSettings)
    assert "flowforge_dev_only" not in capsys.readouterr().out


def test_refuses_one_port_for_the_api_and_its_metrics(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("METRICS_PORT", "8000")
    monkeypatch.setenv("API_PORT", "8000")
    configure_logging()
    with pytest.raises(SystemExit):
        load_settings(ApiSettings)
    assert "METRICS_PORT and API_PORT must be different" in capsys.readouterr().out
