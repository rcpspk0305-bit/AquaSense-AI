-- SQL Schema Setup for AquaSense AI (Imou-Exotel-Telegram Monitoring Application)

-- Singleton system state table (pause switch + dashboard heartbeat)
CREATE TABLE IF NOT EXISTS system_state (
    id UUID PRIMARY KEY,
    is_paused BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
);

-- Seed singleton state row matching SYSTEM_STATE_UUID
INSERT INTO system_state (id, is_paused)
VALUES ('00000000-0000-0000-0000-000000000001', FALSE)
ON CONFLICT (id) DO NOTHING;

-- Alert & status telemetry log table
CREATE TABLE IF NOT EXISTS camera_logs (
    id BIGSERIAL PRIMARY KEY,
    device_id VARCHAR(255) NOT NULL,
    event_type VARCHAR(50) NOT NULL,
    exotel_call_triggered BOOLEAN NOT NULL DEFAULT FALSE,
    telegram_alert_sent BOOLEAN NOT NULL DEFAULT FALSE,
    triggered_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_camera_logs_triggered_at
    ON camera_logs (triggered_at DESC);

