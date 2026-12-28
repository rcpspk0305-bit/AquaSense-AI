import logging
import time
from datetime import datetime, timezone
from supabase import create_client, Client
from app.config import get_secret

logger = logging.getLogger(__name__)

SYSTEM_STATE_UUID = "00000000-0000-0000-0000-000000000001"


def fetch_secret(primary_key: str, section: str = None) -> str:
    """Adaptive secrets resolver delegating to app.config.get_secret with required=True."""
    return get_secret(section or "", primary_key, required=True)


def get_frontend_client() -> Client:
    url = fetch_secret("url", "supabase")
    for key_name in ("anon_key", "anon_public_key", "key"):
        try:
            anon_key = fetch_secret(key_name, "supabase")
            return create_client(url, anon_key)
        except KeyError:
            continue
    raise KeyError("Could not resolve Supabase anon key from configuration.")


def get_backend_service_client() -> Client:
    url = fetch_secret("url", "supabase")
    for key_name in ("service_role_key", "service_key", "key"):
        try:
            service_key = fetch_secret(key_name, "supabase")
            return create_client(url, service_key)
        except KeyError:
            continue
    raise KeyError("Could not resolve Supabase service role key from configuration.")


_UNINITIALIZED = object()

# Module-level client used by functions that don't receive an explicit client arg
supabase_client: Client = _UNINITIALIZED  # type: ignore[assignment]


def _get_module_client():
    """Lazily initialize and return the module-level Supabase service client."""
    global supabase_client
    if supabase_client is _UNINITIALIZED:
        try:
            supabase_client = get_backend_service_client()
        except Exception as e:
            logger.debug("Module-level Supabase client unavailable: %s", str(e))
            supabase_client = None  # type: ignore[assignment]
    return supabase_client


def _execute_with_retry(operation_func, max_attempts: int = 3, base_delay: float = 0.25):
    """Execute a Supabase operation with bounded exponential backoff on transient failures."""
    delay = base_delay
    for attempt in range(1, max_attempts + 1):
        try:
            return operation_func()
        except Exception as e:
            if attempt >= max_attempts:
                raise e
            logger.warning("Supabase operation attempt %d failed: %s. Retrying in %.2fs...", attempt, str(e), delay)
            time.sleep(delay)
            delay *= 2


def get_system_paused(supabase_client=None, *args, **kwargs) -> bool:
    """Fetch the system pause flag from Supabase.

    Accepts optional positional and keyword arguments for thread-safe
    flexibility. The first argument is the explicit Supabase client (defaults to None).
    Keyword ``fallback`` provides the value returned when the DB
    read fails or yields no data (defaults to ``False``).
    """
    fallback = kwargs.get("fallback", False)

    if supabase_client is None:
        supabase_client = _get_module_client()

    if supabase_client is None:
        return fallback

    def op():
        return supabase_client.table("system_state").select("is_paused").eq("id", SYSTEM_STATE_UUID).execute()

    try:
        response = _execute_with_retry(op)
        if response.data and len(response.data) > 0:
            return response.data[0].get("is_paused", fallback)
        return fallback
    except Exception as e:
        logger.error("Error checking system pause status: %s", str(e))
        return fallback


def set_system_paused(value: bool, client=None) -> bool:
    """Update the system pause flag in Supabase.

    Returns True on success, False on failure or when the client is
    unavailable.
    """
    target_client = client if client is not None else _get_module_client()
    if target_client is None:
        return False

    def op():
        return target_client.table("system_state").update({"is_paused": bool(value)}).eq("id", SYSTEM_STATE_UUID).execute()

    try:
        _execute_with_retry(op)
        return True
    except Exception as e:
        logger.error("Error setting system pause status: %s", str(e))
        return False


def update_session_heartbeat(client=None) -> bool:
    """Refresh system_state.updated_at in UTC to signal an active authenticated dashboard."""
    target_client = client if client is not None else _get_module_client()
    if target_client is None:
        return False

    def op():
        return target_client.table("system_state").update({
            "updated_at": datetime.now(timezone.utc).isoformat()
        }).eq("id", SYSTEM_STATE_UUID).execute()

    try:
        _execute_with_retry(op)
        return True
    except Exception as e:
        logger.error("Error updating session heartbeat: %s", str(e))
        return False


def fetch_recent_logs(limit: int = 100, client=None) -> list:
    """Fetch the most recent camera_logs rows ordered by triggered_at descending."""
    target_client = client if client is not None else _get_module_client()
    if target_client is None:
        return []

    def op():
        return target_client.table("camera_logs").select("*").order("triggered_at", desc=True).limit(limit).execute()

    try:
        response = _execute_with_retry(op)
        return response.data or []
    except Exception as e:
        logger.error("Error fetching recent logs: %s", str(e))
        return []


def log_camera_status(supabase_client, device_id, event_type, exotel_success, telegram_success):
    target_client = supabase_client if supabase_client is not None else _get_module_client()
    if target_client is None:
        logger.warning("Skipping camera_logs write: Supabase client unavailable.")
        return None

    # Enforce strict production schema parameters (discards non-existent 'message' column)
    clean_payload = {
        "device_id": str(device_id),
        "event_type": str(event_type).lower(),
        "exotel_call_triggered": bool(exotel_success),
        "telegram_alert_sent": bool(telegram_success),
    }

    def op():
        return target_client.table("camera_logs").insert(clean_payload).execute()

    try:
        return _execute_with_retry(op)
    except Exception as e:
        logger.error("Database write execution failed: %s", str(e))
        return None