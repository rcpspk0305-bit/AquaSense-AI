import typing
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from app.config import Config
from app.exotel_service import get_last_call_timestamp, reset_lockout, trigger_exotel_call
from app.imou_poller import ImouPoller
from app.imou_service import ImouService
from app.lifecycle import app_lifecycle
from app.supabase_service import fetch_secret
from app.telegram_service import TelegramBotPoller


class DummyConfig:
    EXOTEL_SUBDOMAIN = "api.in.exotel.com"
    EXOTEL_SID = "TEST_SID"
    EXOTEL_KEY = "TEST_KEY"
    EXOTEL_TOKEN = "TEST_TOKEN"
    FROM_NUMBER = "+919876543210"
    CALLER_ID = "08012345678"
    APP_ID = "123456"
    EXOTEL_CALL_LOCKOUT_SECONDS = 1800
    IMOU_APP_ID = "test_app_id"
    IMOU_APP_SECRET = "test_app_secret"
    IMOU_API_BASE_URL = "https://openapi.easy4ip.com/openapi"
    IMOU_POLL_INTERVAL_SECONDS = 600
    TELEGRAM_BOT_TOKEN = "dummy_token"
    TELEGRAM_ALLOWED_CHAT_ID = "123456"


def test_imou_poller_annotations_resolvable():
    hints = typing.get_type_hints(ImouPoller.capture_and_analyze_aerator)
    assert "return" in hints


def test_config_exposes_aerator_settings():
    assert hasattr(Config, "AERATOR_ROI")
    assert hasattr(Config, "AERATOR_MOTION_THRESHOLD")
    assert isinstance(Config.AERATOR_MOTION_THRESHOLD, float)


@patch("requests.post")
def test_telegram_bot_proxy_send_message(mock_post):
    mock_resp = MagicMock(status_code=200)
    mock_post.return_value = mock_resp

    poller = TelegramBotPoller(config=DummyConfig)
    sent = poller.bot.send_message("123456", "<b>Aerator recovered</b>", parse_mode="HTML")

    assert sent is True
    mock_post.assert_called_once()
    _, kwargs = mock_post.call_args
    assert kwargs["json"]["chat_id"] == "123456"
    assert kwargs["json"]["parse_mode"] == "HTML"
    assert "Aerator recovered" in kwargs["json"]["text"]


@patch("app.aerator_analyzer.is_night_time", return_value=False)
def test_poller_checks_human_alarms_only_once_per_cycle(mock_night):
    now_str = datetime.now(timezone.utc).isoformat()
    mock_service = MagicMock()
    mock_service.get_access_token.return_value = ("mock_token", None)
    mock_service.get_device_online_status.return_value = (True, None)

    poller = ImouPoller(service=mock_service, call_handler=MagicMock(), device_id="CAM_ONCE_001")
    poller.check_for_human_alarms = MagicMock(return_value=None)

    with patch("db_client.SupabaseDbClient.get_session_heartbeat", return_value=now_str):
        res = poller.run_polling_cycle()

    assert res["status"] == "success"
    poller.check_for_human_alarms.assert_called_once()


@patch("requests.post")
@patch("requests.get")
def test_check_for_human_alarms_finds_non_first_human_alarm(mock_get, mock_post):
    mock_service = MagicMock()
    mock_service.get_access_token.return_value = ("mock_token", None)
    mock_service._generate_signature.return_value = "mock_sig"

    alarm_resp = MagicMock(status_code=200)
    alarm_resp.json.return_value = {
        "result": {
            "data": {
                "alarms": [
                    {"alarmId": "m_1", "name": "normal motion", "picUrl": "https://example.com/1.jpg", "time": "2026-07-05 12:05:00"},
                    {"alarmId": "m_2", "name": "human detection", "picUrl": "https://example.com/2.jpg", "time": "2026-07-05 12:04:00"},
                ]
            }
        }
    }
    tg_resp = MagicMock(status_code=200)
    mock_post.side_effect = [alarm_resp, tg_resp]

    img_resp = MagicMock(status_code=200, content=b"imgbytes")
    mock_get.return_value = img_resp

    poller = ImouPoller(config=DummyConfig, service=mock_service, device_id="CAM_HUMAN_2")
    alarm_id = poller.check_for_human_alarms()

    assert alarm_id == "m_2"
    assert poller.last_processed_alarm_id == "m_2"
    mock_get.assert_called_once_with("https://example.com/2.jpg", timeout=15)


@patch("app.supabase_service.log_camera_status")
@patch("app.exotel_service.send_telegram_notification")
@patch("requests.post")
def test_exotel_paused_aborts_before_telegram_or_db_log(mock_post, mock_tg, mock_log):
    reset_lockout()
    app_lifecycle._is_paused = True
    try:
        res = trigger_exotel_call("CAM_PAUSED_SAFE", config=DummyConfig)
        assert res == {"success": False, "reason": "paused_before_execution"}
        mock_post.assert_not_called()
        mock_tg.assert_not_called()
        mock_log.assert_not_called()
        assert get_last_call_timestamp("CAM_PAUSED_SAFE") == 0.0
    finally:
        app_lifecycle._is_paused = False
        reset_lockout()


def test_supabase_fetch_secret_falls_back_to_env_when_st_secrets_raises(monkeypatch):
    class BrokenSecrets:
        def __contains__(self, item):
            raise FileNotFoundError("No secrets.toml found")

    fake_st = MagicMock()
    fake_st.secrets = BrokenSecrets()

    monkeypatch.setenv("SUPABASE_TEST_FALLBACK_KEY", "resolved_from_env")
    with patch("app.config.st", fake_st):
        assert fetch_secret("test_fallback_key", "supabase") == "resolved_from_env"


@patch("requests.post")
def test_imou_snapshot_retries_on_invalid_token(mock_post):
    invalid_resp = MagicMock(status_code=200, text="INVALID_TOKEN")
    invalid_resp.json.return_value = {"result": {"code": "INVALID_TOKEN", "msg": "invalid token"}}

    token_resp = MagicMock(status_code=200, text="ok")
    token_resp.json.return_value = {"result": {"code": "0", "data": {"accessToken": "fresh_tok", "expireTime": 3600}}}

    snap_resp = MagicMock(status_code=200, text="ok")
    snap_resp.json.return_value = {"result": {"code": "0", "data": {"url": "https://example.com/snap.jpg"}}}

    mock_post.side_effect = [invalid_resp, token_resp, snap_resp]

    service = ImouService(config=DummyConfig)
    service._cached_token = "stale_tok"
    service._token_expires_at = 9999999999.0

    url, err = service.set_device_snap_enhanced("CAM_SNAP_1")
    assert err is None
    assert url == "https://example.com/snap.jpg"
    assert service._cached_token == "fresh_tok"
    assert mock_post.call_count == 3
