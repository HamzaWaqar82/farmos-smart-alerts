"""Configuration and secrets handling (REQ-18)."""

import pytest

from smart_alerts.config.settings import ConfigError, Settings, is_local_url, load_dotenv


def test_settings_read_from_environment_and_dotenv(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "# comment\nSMART_ALERTS_SCORER=iforest\nSMART_ALERTS_TIMEOUT_S=0.5\n"
        "SMART_ALERTS_SCORER_API_KEY='test-from-dotenv-file'\nnot a pair\n"
    )
    env = {
        "SMART_ALERTS_TIMEOUT_S": "0.3",
        "SMART_ALERTS_AI_ENABLED": "no",
        "SMART_ALERTS_SHADOW_SCORER": "",
        "SMART_ALERTS_WARM_UP_DAYS": "7",
    }
    s = Settings.from_env(env, dotenv=dotenv)
    assert s.scorer == "iforest" and s.timeout_s == 0.3  # real env overrides .env
    assert s.ai_enabled is False and s.shadow_scorer is None and s.warm_up_days == 7
    assert s.scorer_api_key == "test-from-dotenv-file"
    assert "test-from-dotenv-file" not in repr(s)  # key hidden from repr / logs


def test_missing_dotenv_and_defaults():
    assert load_dotenv("/nonexistent/.env") == {}
    s = Settings.from_env({}, dotenv=None)
    assert s.scorer == "seasonal" and s.scorer_api_key == ""


@pytest.mark.parametrize(
    "env",
    [
        {"SMART_ALERTS_SCORER_URL": "https://api.openai.com"},
        {"SMART_ALERTS_SCORER_URL": "http://8.8.8.8:80"},
        {"SMART_ALERTS_SCORER": "gpt"},
        {"SMART_ALERTS_SHADOW_SCORER": "gpt"},
        {"SMART_ALERTS_TIMEOUT_S": "fast"},
        {"SMART_ALERTS_TIMEOUT_S": "0"},
        {"SMART_ALERTS_CONFIDENCE_THRESHOLD": "1.5"},
        {"SMART_ALERTS_SENSITIVITY_K": "-1"},
    ],
)
def test_unsafe_or_invalid_configuration_refused(env):
    with pytest.raises(ConfigError):
        Settings.from_env(env, dotenv=None)


@pytest.mark.parametrize(
    ("url", "local"),
    [
        ("http://127.0.0.1:8765", True),
        ("http://localhost", True),
        ("http://10.0.0.5", True),
        ("http://192.168.1.9", True),
        ("http://[::1]:80", True),
        ("http://example.com", False),
        ("http://1.1.1.1", False),
    ],
)
def test_is_local_url(url, local):
    assert is_local_url(url) is local
