"""Seller OAuth authorization and token lifecycle."""

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import httpx

from .errors import (
    AuthorizationError,
    ConfigurationError,
    NetworkError,
    ResponseValidationError,
)
from .models import LAZADA_COUNTRIES, Clock, TokenSet
from .signing import sign_request

AUTHORIZATION_URL = "https://auth.lazada.com/oauth/authorize"
AUTH_API_BASE = "https://auth.lazada.com/rest"
TOKEN_CREATE_PATH = "/auth/token/create"
TOKEN_REFRESH_PATH = "/auth/token/refresh"


def utc_now() -> datetime:
    return datetime.now(UTC)


def build_authorization_url(
    app_key: str,
    redirect_uri: str,
    state: str,
    *,
    force_auth: bool = True,
) -> str:
    if not app_key or not redirect_uri or not state:
        raise ConfigurationError("app_key, redirect_uri, and state are required")
    query = urlencode(
        {
            "response_type": "code",
            "force_auth": str(force_auth).lower(),
            "redirect_uri": redirect_uri,
            "client_id": app_key,
            "state": state,
        }
    )
    return f"{AUTHORIZATION_URL}?{query}"


def _seconds(value: object, name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ResponseValidationError(f"OAuth response has invalid {name}")
    return value


def _optional_string(value: object, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ResponseValidationError(f"OAuth response has invalid {name}")
    return value


def _parse_token_set(payload: Mapping[str, object], now: datetime) -> TokenSet:
    access_token = payload.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        raise ResponseValidationError("OAuth response is missing access_token")
    refresh_token = _optional_string(payload.get("refresh_token"), "refresh_token")
    expires_in = _seconds(payload.get("expires_in"), "expires_in")
    refresh_value = payload.get("refresh_expires_in")
    refresh_expires_in = (
        _seconds(refresh_value, "refresh_expires_in") if refresh_value is not None else None
    )
    account = _optional_string(payload.get("account"), "account")
    country = payload.get("country", "th")
    if not isinstance(country, str) or country.lower() not in LAZADA_COUNTRIES:
        raise ResponseValidationError("OAuth response has invalid country")
    return TokenSet(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_at=now + timedelta(seconds=expires_in),
        refresh_expires_at=(
            now + timedelta(seconds=refresh_expires_in) if refresh_expires_in is not None else None
        ),
        account=account,
        country=country.lower(),
    )


class OAuthClient:
    """Exchange one-use authorization codes and refresh shop tokens."""

    def __init__(
        self,
        app_key: str,
        app_secret: str,
        http: httpx.Client | None = None,
        clock: Clock = utc_now,
        *,
        timeout: float = 30.0,
    ) -> None:
        if not 0.1 <= timeout <= 300:
            raise ConfigurationError("timeout must be between 0.1 and 300 seconds")
        self.app_key = app_key
        self.app_secret = app_secret
        self.http = http or httpx.Client(timeout=timeout)
        self.clock = clock

    def exchange_code(self, code: str) -> TokenSet:
        if not code:
            raise ConfigurationError("Authorization code is required")
        return self._token_request(TOKEN_CREATE_PATH, {"code": code})

    def refresh(self, refresh_token: str) -> TokenSet:
        if not refresh_token:
            raise AuthorizationError("A refresh token is required")
        return self._token_request(TOKEN_REFRESH_PATH, {"refresh_token": refresh_token})

    def _token_request(self, path: str, business_params: Mapping[str, object]) -> TokenSet:
        params: dict[str, object] = dict(business_params)
        params.update(
            {
                "app_key": self.app_key,
                "timestamp": str(int(self.clock().timestamp() * 1000)),
                "sign_method": "sha256",
            }
        )
        params["sign"] = sign_request(path, params, self.app_secret)
        try:
            response = self.http.get(f"{AUTH_API_BASE}{path}", params=params)
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPError as exc:
            raise NetworkError("Unable to reach Lazada authorization service") from exc
        except ValueError as exc:
            raise ResponseValidationError("OAuth response is not valid JSON") from exc
        if not isinstance(payload, Mapping):
            raise ResponseValidationError("OAuth response must be a JSON object")
        response_code = payload.get("code")
        if response_code is not None and str(response_code) != "0":
            raise AuthorizationError(f"Lazada authorization failed ({response_code})")
        return _parse_token_set(payload, self.clock())
