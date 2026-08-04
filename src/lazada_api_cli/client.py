"""Signed Lazada Thailand HTTP client with conservative retries."""

import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime

import httpx

from .errors import (
    APIError,
    AuthorizationError,
    ConfigurationError,
    NetworkError,
    RateLimitError,
    ResponseValidationError,
    SignatureError,
)
from .redaction import redact_message
from .signing import sign_request, stringify_value, validate_api_path

API_BASE = "https://api.lazada.co.th/rest"
RETRYABLE_STATUSES = frozenset({502, 503, 504})
RATE_LIMIT_CODES = frozenset({"apicalllimit", "toomanyrequests"})
TRANSIENT_CODES = frozenset({"servicetimeout"})


def utc_now() -> datetime:
    return datetime.now(UTC)


def _safe_text(value: object, fallback: str) -> str:
    return value if isinstance(value, str) and value else fallback


class LazadaClient:
    """Call Lazada Open Platform endpoints with a shop access token."""

    def __init__(
        self,
        app_key: str,
        app_secret: str,
        access_token: str,
        *,
        timeout: float = 30.0,
        retries: int = 3,
        http: httpx.Client | None = None,
        clock: Callable[[], datetime] = utc_now,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not app_key or not app_secret or not access_token:
            raise ConfigurationError("app_key, app_secret, and access_token are required")
        if not 0.1 <= timeout <= 300:
            raise ConfigurationError("timeout must be between 0.1 and 300 seconds")
        if not 0 <= retries <= 10:
            raise ConfigurationError("retries must be between 0 and 10")
        self.app_key = app_key
        self.app_secret = app_secret
        self.access_token = access_token
        self.timeout = timeout
        self.retries = retries
        self.http = http or httpx.Client(timeout=timeout)
        self.clock = clock
        self.sleep = sleep

    def call(
        self,
        path: str,
        params: Mapping[str, object] | None = None,
        *,
        method: str = "GET",
    ) -> dict[str, object]:
        safe_path = validate_api_path(path)
        request_method = method.upper()
        if request_method not in {"GET", "POST"}:
            raise ConfigurationError("HTTP method must be GET or POST")
        request_params: dict[str, object] = dict(params or {})
        request_params.update(
            {
                "app_key": self.app_key,
                "access_token": self.access_token,
                "timestamp": str(int(self.clock().timestamp() * 1000)),
                "sign_method": "sha256",
            }
        )
        request_params["sign"] = sign_request(safe_path, request_params, self.app_secret)
        wire_params = {
            key: stringify_value(value)
            for key, value in request_params.items()
            if value is not None
        }
        return self._send_with_retry(safe_path, wire_params, request_method)

    def _send_with_retry(
        self,
        path: str,
        params: Mapping[str, str],
        method: str,
    ) -> dict[str, object]:
        max_attempts = self.retries + 1 if method == "GET" else 1
        for attempt in range(max_attempts):
            try:
                response = self.http.request(
                    method,
                    f"{API_BASE}{path}",
                    params=params if method == "GET" else None,
                    data=params if method == "POST" else None,
                    timeout=self.timeout,
                )
            except httpx.TimeoutException as exc:
                if attempt + 1 < max_attempts:
                    self._backoff(attempt)
                    continue
                message = (
                    "Request timed out; write outcome is unknown"
                    if method == "POST"
                    else "Request timed out"
                )
                raise NetworkError(message) from exc
            except httpx.HTTPError as exc:
                if attempt + 1 < max_attempts:
                    self._backoff(attempt)
                    continue
                raise NetworkError("Unable to reach Lazada API") from exc

            if response.status_code == 429:
                if attempt + 1 < max_attempts:
                    self._backoff(attempt)
                    continue
                raise RateLimitError("Lazada API rate limit exceeded")
            if response.status_code in RETRYABLE_STATUSES:
                if attempt + 1 < max_attempts:
                    self._backoff(attempt)
                    continue
                raise NetworkError(f"Lazada API unavailable ({response.status_code})")
            if response.status_code in {401, 403}:
                raise AuthorizationError("Lazada rejected shop authorization")
            if response.is_error:
                raise NetworkError(f"Unexpected Lazada HTTP status {response.status_code}")
            try:
                return self._parse_response(response)
            except (RateLimitError, NetworkError):
                if method == "GET" and attempt + 1 < max_attempts:
                    self._backoff(attempt)
                    continue
                raise
        raise NetworkError("Lazada request failed")

    def _backoff(self, attempt: int) -> None:
        self.sleep(min(0.5 * (2**attempt), 4.0))

    def _parse_response(self, response: httpx.Response) -> dict[str, object]:
        try:
            payload = response.json()
        except ValueError as exc:
            raise ResponseValidationError("Lazada response is not valid JSON") from exc
        if not isinstance(payload, Mapping):
            raise ResponseValidationError("Lazada response must be a JSON object")
        result = dict(payload)
        code = result.get("code")
        if code is None or str(code) == "0":
            return result
        code_text = str(code)
        message = redact_message(
            _safe_text(result.get("message"), "Lazada API request failed"),
            known_secrets=(self.app_secret, self.access_token),
        )
        request_id = result.get("request_id")
        request_id_text = request_id if isinstance(request_id, str) else None
        classification = f"{code_text} {message}".lower()
        normalized_code = code_text.lower()
        if normalized_code in RATE_LIMIT_CODES:
            raise RateLimitError("Lazada API rate limit exceeded")
        if normalized_code in TRANSIENT_CODES:
            raise NetworkError("Lazada API is temporarily unavailable")
        if "sign" in classification:
            raise SignatureError(message)
        if "token" in classification or "auth" in classification:
            raise AuthorizationError(message)
        if "rate" in classification or "manyrequest" in classification:
            raise RateLimitError(message)
        raise APIError(code_text, message, request_id=request_id_text)
