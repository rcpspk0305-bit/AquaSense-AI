import time
import uuid
import hashlib
import logging
import random
import requests
from typing import Optional, Tuple, Dict, Any
from app.config import Config

logger = logging.getLogger(__name__)

def _execute_with_retry(operation_func, max_attempts=3, base_delay=1.0, max_delay=10.0):
    """
    Executes an Imou HTTP API operation function with exponential backoff retries.
    If all attempts fail, it raises the last exception so the caller can handle it.
    """
    attempt = 1
    delay = base_delay
    while True:
        try:
            return operation_func()
        except Exception as e:
            if attempt >= max_attempts:
                logger.error("Imou API call failed after %d consecutive attempts. Error: %s", attempt, str(e))
                raise e
            
            jitter = random.uniform(0, 0.1 * delay)
            sleep_time = min(delay + jitter, max_delay)
            logger.warning("Imou API attempt %d failed: %s. Retrying in %.2f seconds...", attempt, str(e), sleep_time)
            time.sleep(sleep_time)
            attempt += 1
            delay *= 2

class ImouService:
    """
    Service client for interacting with the Imou Open API (easy4ip).
    Handles token authentication and device status queries.
    """
    def __init__(self, config: type = Config):
        self.config = config
        self._cached_token: Optional[str] = None
        self._token_expires_at: float = 0

    def _generate_signature(self, system_time: int, nonce: str, app_secret: str) -> str:
        """
        Generates MD5 signature for Imou Open API requests.
        Format: md5("time:{time},nonce:{nonce},appSecret:{appSecret}")
        """
        clean_secret = str(app_secret).strip()
        raw_str = f"time:{system_time},nonce:{nonce},appSecret:{clean_secret}"
        return hashlib.md5(raw_str.encode("utf-8")).hexdigest().lower()

    def _build_rpc_payload(self, params: Dict[str, Any], ver: str = "1.1") -> Dict[str, Any]:
        """Constructs a signed Imou OpenAPI JSON-RPC request envelope."""
        system_time = int(time.time())
        nonce = str(uuid.uuid4()).replace("-", "")
        app_id = str(self.config.IMOU_APP_ID).strip()
        sign = self._generate_signature(system_time, nonce, self.config.IMOU_APP_SECRET)
        return {
            "system": {
                "ver": ver,
                "sign": sign,
                "appId": app_id,
                "time": system_time,
                "nonce": nonce,
            },
            "params": params,
            "id": str(uuid.uuid4()).replace("-", ""),
        }

    @staticmethod
    def _is_invalid_token_response(response, data: Dict[str, Any]) -> Tuple[bool, str]:
        """Checks whether an Imou API response indicates an expired or invalid token."""
        result = data.get("result") or {}
        err_code = str(result.get("code") or data.get("code") or "").strip()
        err_msg = str(result.get("msg") or data.get("desc") or data.get("msg") or "").strip()
        resp_text_lower = str(getattr(response, "text", "") or "").lower()
        err_msg_lower = err_msg.lower()

        is_invalid = (
            err_code in ("INVALID_TOKEN", "10001")
            or "inactive_session" in err_msg_lower
            or "inactive_session" in resp_text_lower
            or "invalid_token" in err_msg_lower
            or "invalid_token" in resp_text_lower
        )
        return is_invalid, err_code

    def _post_rpc_with_token_retry(
        self,
        endpoint: str,
        build_params,
        access_token: Optional[str] = None,
        timeout: int = 10,
        retry_on_invalid: bool = True,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Posts a signed Imou RPC request and retries once with a refreshed token if expired."""
        if not access_token:
            token, err = self.get_access_token()
            if err or not token:
                return None, f"Could not obtain access token: {err}"
            access_token = token

        url = f"{self.config.IMOU_API_BASE_URL.rstrip('/')}/{endpoint.lstrip('/')}"
        payload = self._build_rpc_payload(build_params(access_token), ver="1.1")

        def op():
            return requests.post(url, json=payload, timeout=timeout)

        response = _execute_with_retry(op)

        data: Dict[str, Any] = {}
        try:
            data = response.json()
        except Exception:
            pass

        is_invalid, err_code = self._is_invalid_token_response(response, data)
        if is_invalid and retry_on_invalid:
            logger.warning(
                "Imou session inactive/expired ('inactive_session' / 'INVALID_TOKEN' / code: %s). "
                "Clearing cached token and invoking root token acquisition to retry...",
                err_code,
            )
            self._cached_token = None
            self._token_expires_at = 0

            new_token, token_err = self.get_access_token(force_refresh=True)
            if token_err or not new_token:
                logger.error("Auto-refresh retry failed because new token could not be obtained: %s", token_err)
                return None, f"Token auto-refresh failed: {token_err}"

            logger.info("Retrying Imou %s with refreshed token.", endpoint)
            return self._post_rpc_with_token_retry(
                endpoint,
                build_params,
                access_token=new_token,
                timeout=timeout,
                retry_on_invalid=False,
            )

        if response.status_code != 200:
            err_msg = f"HTTP Error {response.status_code}: {response.text}"
            logger.error("Failed Imou %s request: %s", endpoint, err_msg)
            return None, err_msg

        return data, None

    def get_access_token(self, force_refresh: bool = False) -> Tuple[Optional[str], Optional[str]]:
        """
        Fetches an open API accessToken from https://openapi-sg.easy4ip.com/openapi/accessToken.
        Uses cached token if valid and not expired.

        :return: Tuple of (accessToken, error_message)
        """
        now = time.time()
        # EXPIRY-BASED TOKEN CACHING: Store the Imou accessToken in local memory with its exact expiration timestamp
        if not force_refresh and self._cached_token and now < self._token_expires_at:
            logger.debug("Using cached Imou access token. Expires in %d seconds", int(self._token_expires_at - now))
            return self._cached_token, None

        url = "https://openapi-sg.easy4ip.com/openapi/accessToken"
        payload = self._build_rpc_payload(params={}, ver="1.0")

        logger.info("Fetching new Imou access token from %s", url)
        try:
            def op():
                return requests.post(url, json=payload, timeout=10)
            response = _execute_with_retry(op)
            if response.status_code != 200:
                err_msg = f"HTTP Error {response.status_code}: {response.text}"
                logger.error("Failed to fetch Imou access token: %s", err_msg)
                return None, err_msg

            data = response.json()
            # Parse result data according to Imou OpenAPI standard JSON-RPC format
            result = data.get("result", {})
            result_data = result.get("data", {})

            access_token = (
                result_data.get("accessToken") or
                result.get("accessToken") or
                data.get("accessToken")
            )

            if not access_token:
                err_msg = f"No accessToken in Imou response: {data}"
                logger.error(err_msg)
                return None, err_msg

            # Cache token with its exact expiration timestamp (default: 3600 seconds if not provided)
            expire_seconds = int(result_data.get("expireTime", 3600))
            self._cached_token = access_token
            # Subtract 60 seconds as a safe buffer window
            self._token_expires_at = now + expire_seconds - 60
            logger.info("Successfully obtained Imou access token. Cache set to expire in %d seconds.", expire_seconds)
            return access_token, None

        except Exception as e:
            err_msg = f"Exception while requesting access token: {str(e)}"
            logger.exception(err_msg)
            return None, err_msg

    def get_device_online_status(
        self,
        device_id: str,
        access_token: Optional[str] = None,
        retry_on_invalid: bool = True
    ) -> Tuple[Optional[bool], Optional[str]]:
        """
        Queries the device online status via Imou API (deviceOnline or listDeviceOnline endpoint).

        :param device_id: The Imou camera Device ID / Serial Number.
        :param access_token: Optional token, fetched automatically if not provided.
        :param retry_on_invalid: If True, automatically clears token cache and retries once on token failure.
        :return: Tuple of (is_online: bool | None, error_message: str | None)
                 is_online is True if camera is online, False if offline, None if request failed.
        """
        logger.info("Querying Imou device online status for device '%s'", device_id)
        try:
            data, err = self._post_rpc_with_token_retry(
                "deviceOnline",
                lambda tok: {"token": tok, "accessToken": tok, "deviceId": device_id},
                access_token=access_token,
                timeout=10,
                retry_on_invalid=retry_on_invalid,
            )
            if err or data is None:
                return None, err

            result = data.get("result") or {}
            result_data = result.get("data", {})

            # Check online status in response (can be onLine, status, channels, etc.)
            raw_status = (
                result_data.get("onLine") or
                result_data.get("status") or
                result.get("onLine") or
                data.get("onLine")
            )

            # Support list channel response
            if raw_status is None and "channels" in result_data and len(result_data["channels"]) > 0:
                raw_status = result_data["channels"][0].get("onLine")

            if raw_status is None:
                err_msg = f"Could not parse online status from Imou response: {data}"
                logger.error(err_msg)
                return None, err_msg

            status_str = str(raw_status).strip().lower()
            is_online = status_str in ("1", "true", "online", "on")

            logger.info("Device '%s' online status: %s (raw: %s)", device_id, "ONLINE" if is_online else "OFFLINE", raw_status)
            return is_online, None

        except Exception as e:
            err_msg = f"Exception while querying device online status: {str(e)}"
            logger.exception(err_msg)
            return None, err_msg

    def check_camera_online_status(
        self,
        device_id: str,
        access_token: Optional[str] = None,
        retry_on_invalid: bool = True
    ) -> Tuple[Optional[bool], Optional[str]]:
        """
        Wrapper/Alias for checking device online status.
        Wrap the API request in a try-except block or a status-code checker.
        """
        return self.get_device_online_status(device_id, access_token=access_token, retry_on_invalid=retry_on_invalid)

    def set_device_snap_enhanced(self, device_id: str, channel_id: str = "0", access_token: Optional[str] = None) -> Tuple[Optional[str], Optional[str]]:
        """
        Takes a live snapshot of the camera via setDeviceSnapEnhanced.
        Returns Tuple of (snapshot_url: str | None, error_message: str | None).
        """
        logger.info("Triggering setDeviceSnapEnhanced for device '%s' channel '%s'", device_id, channel_id)
        try:
            data, err = self._post_rpc_with_token_retry(
                "setDeviceSnapEnhanced",
                lambda tok: {
                    "token": tok,
                    "accessToken": tok,
                    "deviceId": device_id,
                    "channelId": str(channel_id),
                },
                access_token=access_token,
                timeout=15,
                retry_on_invalid=True,
            )
            if err or data is None:
                return None, err

            result = data.get("result", {})
            result_data = result.get("data", {})

            snap_url = (
                result_data.get("url") or
                result.get("url") or
                data.get("url")
            )

            if not snap_url:
                err_msg = f"Could not parse snapshot URL from Imou response: {data}"
                logger.error(err_msg)
                return None, err_msg

            logger.info("Successfully obtained snapshot URL for device '%s': %s", device_id, snap_url)
            return snap_url, None

        except Exception as e:
            err_msg = f"Exception while triggering setDeviceSnapEnhanced: {str(e)}"
            logger.exception(err_msg)
            return None, err_msg


# Global service instance
imou_service = ImouService()

