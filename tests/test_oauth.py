from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from lazada_api_cli.errors import AuthorizationError, ResponseValidationError
from lazada_api_cli.oauth import OAuthClient, build_authorization_url

NOW = datetime(2026, 8, 4, 2, 0, tzinfo=UTC)


def token_response() -> dict[str, object]:
    return {
        "access_token": "new-access",
        "refresh_token": "new-refresh",
        "expires_in": 3600,
        "refresh_expires_in": 86400,
        "country": "th",
        "account": "seller@example.com",
        "code": "0",
        "request_id": "request-1",
    }


def test_authorization_url_encodes_callback_and_state() -> None:
    url = build_authorization_url(
        app_key="123",
        redirect_uri="https://localhost/callback?a=1",
        state="opaque-state",
    )

    parsed = urlsplit(url)
    assert parsed.scheme == "https"
    assert parsed.netloc == "auth.lazada.com"
    assert parsed.path == "/oauth/authorize"
    assert parse_qs(parsed.query) == {
        "client_id": ["123"],
        "redirect_uri": ["https://localhost/callback?a=1"],
        "response_type": ["code"],
        "force_auth": ["true"],
        "state": ["opaque-state"],
    }


def test_exchange_code_calls_signed_central_auth_endpoint() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.host == "auth.lazada.com"
        assert request.url.path == "/rest/auth/token/create"
        params = dict(request.url.params)
        assert params["code"] == "one-use-code"
        assert params["app_key"] == "123"
        assert params["sign_method"] == "sha256"
        assert len(params["sign"]) == 64
        assert params["sign"].isupper()
        assert "access_token" not in params
        return httpx.Response(200, json=token_response())

    oauth = OAuthClient(
        app_key="123",
        app_secret="secret",
        http=httpx.Client(transport=httpx.MockTransport(handler)),
        clock=lambda: NOW,
    )

    tokens = oauth.exchange_code("one-use-code")

    assert tokens.access_token == "new-access"
    assert tokens.refresh_token == "new-refresh"
    assert tokens.expires_at == NOW + timedelta(seconds=3600)
    assert tokens.refresh_expires_at == NOW + timedelta(seconds=86400)


def test_refresh_uses_refresh_endpoint_and_latest_token() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rest/auth/token/refresh"
        assert request.url.params["refresh_token"] == "current-refresh"
        return httpx.Response(200, json=token_response())

    oauth = OAuthClient(
        app_key="123",
        app_secret="secret",
        http=httpx.Client(transport=httpx.MockTransport(handler)),
        clock=lambda: NOW,
    )

    assert oauth.refresh("current-refresh").refresh_token == "new-refresh"


def test_oauth_error_does_not_echo_authorization_code() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"code": "IllegalAccessToken", "message": "denied"})

    oauth = OAuthClient(
        app_key="123",
        app_secret="secret",
        http=httpx.Client(transport=httpx.MockTransport(handler)),
        clock=lambda: NOW,
    )

    with pytest.raises(AuthorizationError) as error:
        oauth.exchange_code("sensitive-code")

    assert "sensitive-code" not in str(error.value)


def test_oauth_rejects_malformed_success_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"code": "0", "expires_in": "tomorrow"})

    oauth = OAuthClient(
        app_key="123",
        app_secret="secret",
        http=httpx.Client(transport=httpx.MockTransport(handler)),
        clock=lambda: NOW,
    )

    with pytest.raises(ResponseValidationError):
        oauth.exchange_code("one-use-code")


def test_oauth_rejects_unknown_country_code() -> None:
    payload = token_response()
    payload["country"] = "unknown"
    oauth = OAuthClient(
        app_key="123",
        app_secret="secret",
        http=httpx.Client(
            transport=httpx.MockTransport(lambda request: httpx.Response(200, json=payload))
        ),
        clock=lambda: NOW,
    )

    with pytest.raises(ResponseValidationError, match="country"):
        oauth.exchange_code("one-use-code")
