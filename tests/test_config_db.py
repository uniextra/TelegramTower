import sqlite3
import pytest
from unittest.mock import patch

from config_db import ConfigDB

VALID_TOKEN = "123456:abcdefABCDEF1234567890abcdef12345"
VALID_CHAT = "999888"


@pytest.fixture
def temp_db(tmp_path):
    db_file = tmp_path / "test_config.db"
    return str(db_file)


def test_init_db_pragmas(temp_db):
    db = ConfigDB(temp_db)
    with sqlite3.connect(temp_db) as conn:
        journal_mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        # In SQLite, WAL mode is persisted on file
        assert journal_mode.lower() == "wal"


def test_sqlite_connect_timeout(temp_db):
    with patch("sqlite3.connect", wraps=sqlite3.connect) as mock_connect:
        db = ConfigDB(temp_db)
        # Verify that connect was called with timeout=15
        assert any(
            call.kwargs.get("timeout") == 15 or (len(call.args) > 1 and call.args[1] == 15)
            for call in mock_connect.call_args_list
        )


def test_config_db_get_set(temp_db):
    db = ConfigDB(temp_db)
    db.set_config("test_key", "test_val")
    assert db.get_config("test_key") == "test_val"
    assert db.get_config("nonexistent", "default") == "default"


def test_bot_credentials_get_set(temp_db):
    db = ConfigDB(temp_db)
    assert db.get_bot_token() is None
    assert db.get_chat_id() is None
    db.set_bot_token(VALID_TOKEN)
    db.set_chat_id(VALID_CHAT)
    assert db.get_bot_token() == VALID_TOKEN
    assert db.get_chat_id() == VALID_CHAT


def test_bot_credentials_validation(temp_db):
    db = ConfigDB(temp_db)
    with pytest.raises(ValueError):
        db.set_bot_token("invalid_token")

    with pytest.raises(ValueError):
        db.set_chat_id("invalid!chat")


def test_container_settings_migration_and_no_collision(temp_db):
    # Pre-populate legacy config table with potentially colliding names
    with sqlite3.connect(temp_db) as conn:
        conn.execute("CREATE TABLE config (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("INSERT INTO config VALUES ('auto_app_last_updated_prod', '1')")
        conn.execute("INSERT INTO config VALUES ('last_updated_app_last_updated_prod', '2026-11-01T10:00:00Z')")
        conn.execute("INSERT INTO config VALUES ('last_updated_simple', '2026-11-02T10:00:00Z')")
        conn.commit()

    # Initializing ConfigDB should auto-migrate into container_settings
    db = ConfigDB(temp_db)

    # Check that app_last_updated_prod is correctly retrieved without key corruption
    assert db.get_auto_update("app_last_updated_prod") is True
    all_updated = db.get_all_last_updated()
    assert "app_last_updated_prod" in all_updated
    assert all_updated["app_last_updated_prod"] == "2026-11-01T10:00:00Z"
    assert all_updated["simple"] == "2026-11-02T10:00:00Z"


def test_last_checked_storage(temp_db):
    db = ConfigDB(temp_db)
    assert db.get_all_last_checked() == {}

    db.set_last_checked("soulsync-webui", "2026-12-14T15:06:03+00:00")
    all_checked = db.get_all_last_checked()
    assert all_checked == {"soulsync-webui": "2026-12-14T15:06:03+00:00"}


def test_active_hours_logic(temp_db):
    import datetime
    db = ConfigDB(temp_db)

    # Defaults: disabled, 08:00 to 02:00
    assert db.get_active_hours_enabled() is False
    assert db.get_active_hours_start() == "08:00"
    assert db.get_active_hours_end() == "02:00"

    # When disabled, is_in_active_hours is always False
    now_day = datetime.datetime(2026, 10, 9, 14, 0)
    assert db.is_in_active_hours(now_day) is False

    # Enable
    db.set_active_hours_enabled(True)
    assert db.get_active_hours_enabled() is True

    # Test crossing midnight: 08:00 to 02:00
    # 14:00 -> within active hours
    assert db.is_in_active_hours(datetime.datetime(2026, 10, 9, 14, 0)) is True
    # 23:59 -> within active hours
    assert db.is_in_active_hours(datetime.datetime(2026, 10, 9, 23, 59)) is True
    # 01:30 -> within active hours
    assert db.is_in_active_hours(datetime.datetime(2026, 10, 10, 1, 30)) is True
    # 02:00 -> outside active hours (update window!)
    assert db.is_in_active_hours(datetime.datetime(2026, 10, 10, 2, 0)) is False
    # 04:00 -> outside active hours
    assert db.is_in_active_hours(datetime.datetime(2026, 10, 10, 4, 0)) is False
    # 07:59 -> outside active hours
    assert db.is_in_active_hours(datetime.datetime(2026, 10, 10, 7, 59)) is False

    # Test seconds until end: at 14:00, target 02:00 tomorrow (12 hours = 43200s)
    secs = db.get_seconds_until_active_hours_end(datetime.datetime(2026, 10, 9, 14, 0))
    assert secs == 12 * 3600

    # At 01:00 on the same night, target 02:00 (1 hour = 3600s)
    secs_night = db.get_seconds_until_active_hours_end(datetime.datetime(2026, 10, 10, 1, 0))
    assert secs_night == 3600

    # Test non-crossing midnight: 09:00 to 18:00
    db.set_active_hours_start("09:00")
    db.set_active_hours_end("18:00")
    assert db.is_in_active_hours(datetime.datetime(2026, 10, 9, 8, 59)) is False
    assert db.is_in_active_hours(datetime.datetime(2026, 10, 9, 9, 0)) is True
    assert db.is_in_active_hours(datetime.datetime(2026, 10, 9, 17, 59)) is True
    assert db.is_in_active_hours(datetime.datetime(2026, 10, 9, 18, 0)) is False


def test_notified_update_methods(temp_db):
    db = ConfigDB(temp_db)
    assert db.get_notified_update("my_container") is None

    db.set_notified_update("my_container", "sha256:abc123")
    assert db.get_notified_update("my_container") == "sha256:abc123"

    db.clear_notified_update("my_container")
    assert db.get_notified_update("my_container") is None


def test_container_logs(temp_db):
    db = ConfigDB(temp_db)
    # Empty initially
    assert db.get_container_logs("nginx") == []

    # Add logs
    db.add_container_log("nginx", "update_detected", "v1.25 -> v1.26")
    db.add_container_log("nginx", "notified", "Telegram notification sent")
    db.add_container_log("redis", "snoozed", "Muted for 30 days")

    logs_nginx = db.get_container_logs("nginx")
    assert len(logs_nginx) == 2
    # Most recent first
    assert logs_nginx[0]["event_type"] == "notified"
    assert logs_nginx[0]["details"] == "Telegram notification sent"
    assert logs_nginx[1]["event_type"] == "update_detected"

    logs_redis = db.get_container_logs("redis")
    assert len(logs_redis) == 1
    assert logs_redis[0]["event_type"] == "snoozed"

    # Test get_all_container_logs grouped
    all_logs = db.get_all_container_logs(limit_per_container=5)
    assert "nginx" in all_logs
    assert "redis" in all_logs
    assert len(all_logs["nginx"]) == 2
    assert len(all_logs["redis"]) == 1

    # Test pruning: insert 55 logs for nginx
    for i in range(55):
        db.add_container_log("nginx", "ping", f"ping {i}")

    logs_pruned = db.get_container_logs("nginx", limit=100)
    assert len(logs_pruned) <= 50
    # The most recent should be ping 54
    assert logs_pruned[0]["details"] == "ping 54"


def test_bot_token_encryption_at_rest(temp_db, monkeypatch):
    monkeypatch.setenv("CONFIG_ENCRYPTION_KEY", "my-super-secret-master-key")
    db = ConfigDB(temp_db)
    db.set_bot_token(VALID_TOKEN)

    raw_stored = db.get_config("bot_token")
    assert raw_stored.startswith("enc:v1:")
    assert VALID_TOKEN not in raw_stored
    assert db.get_bot_token() == VALID_TOKEN

    # Wrong key fails safely
    monkeypatch.setenv("CONFIG_ENCRYPTION_KEY", "wrong-key")
    assert db.get_bot_token() is None

    # Restore key and test tamper detection
    monkeypatch.setenv("CONFIG_ENCRYPTION_KEY", "my-super-secret-master-key")
    tampered = raw_stored[:-4] + ("AAAA" if raw_stored[-4:] != "AAAA" else "BBBB")
    db.set_config("bot_token", tampered)
    assert db.get_bot_token() is None

    # Legacy plaintext fallback remains readable when encryption key is set
    db.set_config("bot_token", VALID_TOKEN)
    assert db.get_bot_token() == VALID_TOKEN

