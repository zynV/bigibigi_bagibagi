import os

import pytest

from ..party_bot import config


@pytest.fixture
def environment(monkeypatch, tmp_path):
    # Each test has its own .env; never read the developer's credentials.
    for key in list(os.environ):
        if key in config.Settings.__annotations__ or key in {
            "BOT_TOKEN", "OPENAI_API_KEY", "GROUP_CHAT_ID", "ADMIN_USER_IDS", "MESSAGE_THREAD_ID",
            "CHECK_MIN_MINUTES", "CHECK_MAX_MINUTES", "QUIET_START_HOUR", "QUIET_END_HOUR",
            "MAX_MESSAGES_PER_DAY", "MAX_MESSAGES_PER_HOUR", "MAX_AI_CALLS_PER_DAY",
            "DATABASE_PATH", "OPENAI_MODEL", "BOT_NAME", "TIMEZONE", "HISTORY_LIMIT",
            "REPLY_COOLDOWN_SECONDS", "CHAT_COOLDOWN_SECONDS", "DEBOUNCE_SECONDS", "IDLE_MINUTES",
        }:
            monkeypatch.delenv(key)
    monkeypatch.setattr(config, "PROJECT_DIR", tmp_path)
    (tmp_path / ".env").write_text(
        "BOT_TOKEN=123:fake\nOPENAI_API_KEY=fake\nGROUP_CHAT_ID=-100123\nADMIN_USER_IDS=1,2\n",
        encoding="utf-8",
    )
    return tmp_path


def test_env_loads_from_bot_folder_and_database_is_anchored(environment):
    settings = config.Settings.from_env()
    assert settings.chat_id == -100123
    assert settings.admins == frozenset({1, 2})
    assert settings.database == environment / "data" / "new_year.sqlite3"


@pytest.mark.parametrize("key,value", [("GROUP_CHAT_ID", "42"), ("ADMIN_USER_IDS", "1,0"),
                                       ("DEBOUNCE_SECONDS", "0"), ("QUIET_END_HOUR", "25"),
                                       ("MESSAGE_THREAD_ID", "bad"), ("CHECK_MAX_MINUTES", "2")])
def test_bad_configuration_fails_before_network_calls(environment, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(ValueError):
        config.Settings.from_env()
