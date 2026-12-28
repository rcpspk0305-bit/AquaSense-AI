import os
from dotenv import load_dotenv

# Load environment variables from .env file if present
load_dotenv()

try:
    import streamlit as st
except ImportError:
    st = None

def get_secret(section: str, key: str, default: str = "", required: bool = False) -> str:
    """
    Retrieves secret from streamlit st.secrets (supporting nested [section] key structures
    and flat keys, case-insensitively) or falls back to environment variables.
    """
    flat_upper = f"{section.upper()}_{key.upper()}" if section else key.upper()
    flat_lower = f"{section.lower()}_{key.lower()}" if section else key.lower()

    if st is not None:
        # 1. Try nested structure: st.secrets[section][key] (case-insensitive section & key)
        if section:
            for sec_name in (section, section.lower(), section.upper()):
                try:
                    if sec_name in st.secrets:
                        sec_block = st.secrets[sec_name]
                        if hasattr(sec_block, "get") or isinstance(sec_block, dict):
                            for candidate in (key, key.lower(), key.upper()):
                                if candidate in sec_block:
                                    return str(sec_block[candidate]).strip()
                except Exception:
                    pass

        # 2. Try flat prefixed keys: st.secrets["SECTION_KEY"] / st.secrets["section_key"]
        for candidate in (flat_upper, flat_lower):
            try:
                if candidate in st.secrets:
                    return str(st.secrets[candidate]).strip()
            except Exception:
                pass

        # 3. Try direct flat keys: st.secrets[key] / st.secrets[KEY] / st.secrets[key.lower()]
        for candidate in (key, key.upper(), key.lower()):
            try:
                if candidate in st.secrets:
                    return str(st.secrets[candidate]).strip()
            except Exception:
                pass

    # 4. Fallback to environment variables
    for env_name in (flat_upper, flat_lower, key.upper(), key.lower(), key):
        val = os.getenv(env_name)
        if val is not None:
            return val.strip()

    if required:
        raise KeyError(f"Configuration parameter '{key}' under section '{section}' could not be resolved.")

    return default

class Config:
    """
    Application Configuration loaded from st.secrets (Streamlit toml) or Environment variables.
    Embedded constants for Exotel, Imou, and Telegram Integrations.
    """
    EXOTEL_SUBDOMAIN = get_secret("exotel", "subdomain", "api.in.exotel.com")
    EXOTEL_SID = get_secret("exotel", "sid", "YOUR_EXOTEL_ACCOUNT_SID")
    EXOTEL_KEY = get_secret("exotel", "key", "YOUR_EXOTEL_API_KEY")
    EXOTEL_TOKEN = get_secret("exotel", "token", "YOUR_EXOTEL_API_TOKEN")
    FROM_NUMBER = get_secret("exotel", "from_number", "YOUR_PERSONAL_VERIFIED_MOBILE")
    CALLER_ID = get_secret("exotel", "caller_id", "YOUR_EXOPHONE_VIRTUAL_NUMBER")
    APP_ID = get_secret("exotel", "app_id", "YOUR_EXOTEL_APP_ID")

    # Agent Lockout Setting (default: 1800 seconds / 30 minutes)
    EXOTEL_CALL_LOCKOUT_SECONDS = int(get_secret("exotel", "call_lockout_seconds", "1800"))

    # Imou OpenAPI Settings (Optimized default polling interval: 600s / 10 mins to protect quota)
    IMOU_APP_ID = get_secret("imou", "app_id", "YOUR_IMOU_APP_ID")
    IMOU_APP_SECRET = get_secret("imou", "app_secret", "YOUR_IMOU_APP_SECRET")
    IMOU_DEVICE_ID = get_secret("imou", "device_id", "YOUR_IMOU_DEVICE_ID")
    IMOU_POLL_INTERVAL_SECONDS = int(get_secret("imou", "poll_interval_seconds", "600"))
    IMOU_API_BASE_URL = get_secret("imou", "api_base_url", "https://openapi-sg.easy4ip.com/openapi")

    # Telegram Bot Control Plane Credentials
    TELEGRAM_BOT_TOKEN = get_secret("telegram", "bot_token", "YOUR_TELEGRAM_BOT_TOKEN")
    TELEGRAM_ALLOWED_CHAT_ID = get_secret("telegram", "allowed_chat_id", "YOUR_TELEGRAM_ALLOWED_CHAT_ID")

    # Safety buffer delay in seconds (default: 180 seconds / 3 minutes)
    BUFFER_DELAY_SECONDS = int(get_secret("general", "buffer_delay_seconds", "180"))

    # Aerator Computer Vision Settings
    AERATOR_ROI = get_secret("aerator", "roi", "")
    AERATOR_MOTION_THRESHOLD = float(get_secret("aerator", "motion_threshold", "1.5"))

    # Flask settings (no longer running server, but kept as boolean flag)
    DEBUG = get_secret("flask", "env", "") == "development"

    # Supabase Configuration
    SUPABASE_URL = get_secret("supabase", "url", "YOUR_SUPABASE_URL")
    SUPABASE_KEY = get_secret("supabase", "key", "YOUR_SUPABASE_SERVICE_ROLE_KEY")
    SUPABASE_ANON_KEY = get_secret("supabase", "anon_key", "")

