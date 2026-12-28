# AquaSense AI

Watches one Imou camera over an aquaculture site. It raises Telegram messages and Exotel voice calls when the camera drops offline, a person is detected, or (18:00-06:00 IST) the aerator wheel stops turning. A Streamlit dashboard shows alert history and a pause switch.

## Safety: alerts are real

`app/config.py` loads the live `.env` on import, so importing `app` in a script or test can message and phone real people.

- Run tests with dummy Telegram credentials, because some poller tests leave `send_telegram_notification` unmocked. Use a dummy rather than the `YOUR_...` placeholder, which makes one test fail:
  - PowerShell: `$env:TELEGRAM_BOT_TOKEN='dummy'; $env:TELEGRAM_ALLOWED_CHAT_ID='0'; python -m pytest`
  - Bash: `TELEGRAM_BOT_TOKEN=dummy TELEGRAM_ALLOWED_CHAT_ID=0 python -m pytest`
- In new tests, patch `requests.post` / `requests.get` and pass a fake `config` class to anything that sends.
- `streamlit run streamlit_app.py` starts the live poller and Telegram bot. Ask the user before running it.

## How it fits together

One Streamlit process does everything. `streamlit_app.py` starts two daemon threads through `@st.cache_resource`:

- `app/imou_poller.py`: each cycle checks human alarms, the aerator (at night), then camera online status.
- `app/telegram_service.py`: long-polls bot commands (`/pause`, `/status`, `/checknow`, `/snapshot`, `/testcall`, `/stop`), and holds the send helpers.

Every voice call goes through `trigger_exotel_call` in `app/exotel_service.py`, which owns the lockout and the 20-minute global quiet zone, writes the `camera_logs` row, and sends the matching Telegram text.

`app/webhook.py` has no HTTP route or caller; only tests use it. `Procfile` and the README's Flask agent are leftovers from an earlier version.

## Traps

- **Polling needs an open dashboard.** `run_polling_cycle` skips unless `system_state.updated_at` is under 30 seconds old, and only a logged-in dashboard refreshes it. `/checknow` bypasses this.
- **Two offline alert paths.** The poller calls Exotel directly with `ignore_lockout=True` and also feeds `DeviceManager`, whose buffer timer calls Exotel again. Consider both when changing alert timing.
- **Alert state is in memory.** Escalation rounds, lockouts and the last alarm ID reset on every restart or redeploy.
- **The database is the source of truth for pause.** Use `app_lifecycle.is_paused`; reading it queries Supabase.
- **`supabase_schema.sql` does not match the code.** The code expects:
  - `system_state`: `id` (the UUID in `SYSTEM_STATE_UUID`), `is_paused`, `updated_at`
  - `camera_logs`: `device_id`, `event_type`, `exotel_call_triggered`, `telegram_alert_sent`, `triggered_at`
- **Three secret resolvers.** `Config`/`get_secret`, `fetch_exotel_credential` and `supabase_service.fetch_secret` use different lookup orders. A new setting goes in `Config`; `fetch_secret` raises when no `secrets.toml` exists, even if `.env` has the value.
- **Imports are deliberately lazy** inside functions in several modules to break cycles (lifecycle, poller, telegram, supabase). Check for a cycle before moving one to module level.
- **Tests replace the `supabase` package** with a `MagicMock` (`tests/conftest.py`), so a passing suite says nothing about real queries or column names.

## Conventions

- Service functions report failure by return value: `(value, error)` tuples in `imou_service`, `{"success": bool, "reason": ...}` from Exotel, `bool` from Telegram senders. Check it; they rarely raise.
- Store timestamps in UTC and show them in IST with `format_to_ist`.
- Telegram text uses HTML in `send_telegram_notification` and Markdown by default in the photo senders.
- Pushing to `main` includes empty heartbeat commits from `.github/workflows/keep_awake.yml` every 6 hours, so pull before pushing.
