from collections.abc import Callable
from datetime import UTC, datetime

import httpx
import pytest

from lazada_api_cli.client import LazadaClient
from lazada_api_cli.errors import (
    APIError,
    AuthorizationError,
    ConfigurationError,
    NetworkError,
    RateLimitError,
    ResponseValidationError,
    SignatureError,
)

NOW = datetime(2026, 8, 4, 2, 30, tzinfo=UTC)


def make_client(
    handler: httpx.MockTransport | Callable[[httpx.Request], httpx.Response],
    *,
    retries: int = 2,
    sleep=lambda _seconds: None,
) -> LazadaClient:
    transport = (
        handler if isinstance(handler, httpx.MockTransport) else httpx.MockTransport(handler)
    )
    return LazadaClient(
        app_key="123",
        app_secret="secret",
        access_token="access",
        retries=retries,
        http=httpx.Client(transport=transport),
        clock=lambda: NOW,
        sleep=sleep,
    )


def test_successful_get_contains_signed_common_parameters() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url == httpx.URL(
            "https://api.lazada.co.th/rest/orders/get", params=request.url.params
        )
        params = dict(request.url.params)
        assert params["app_key"] == "123"
        assert params["access_token"] == "access"
        assert params["timestamp"] == "1785810600000"
        assert params["sign_method"] == "sha256"
        assert params["status"] == "all"
        assert len(params["sign"]) == 64
        assert params["sign"].isupper()
        return httpx.Response(200, json={"code": "0", "data": {"orders": []}})

    result = make_client(handler).call("/orders/get", {"status": "all"})

    assert result == {"code": "0", "data": {"orders": []}}


@pytest.mark.parametrize("method", ["PUT", "DELETE", "PATCH"])
def test_client_rejects_unsupported_methods(method: str) -> None:
    with pytest.raises(ConfigurationError, match="GET or POST"):
        make_client(lambda request: httpx.Response(200, json={})).call("/orders/get", method=method)


def test_get_retries_timeout_then_succeeds() -> None:
    attempts = 0
    delays: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise httpx.ReadTimeout("temporary", request=request)
        return httpx.Response(200, json={"code": "0", "data": {}})

    result = make_client(handler, retries=2, sleep=delays.append).call("/orders/get")

    assert result["code"] == "0"
    assert attempts == 3
    assert delays == [0.5, 1.0]


def test_post_is_not_retried_after_read_timeout() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ReadTimeout("unknown outcome", request=request)

    with pytest.raises(NetworkError, match="unknown"):
        make_client(handler, retries=3).call(
            "/product/stock/sellable/update", {"payload": "{}"}, method="POST"
        )

    assert attempts == 1


def test_http_429_becomes_rate_limit_error_after_retries() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(429, json={"code": "TooManyRequests", "message": "slow"})

    with pytest.raises(RateLimitError):
        make_client(handler, retries=1).call("/orders/get")

    assert attempts == 2


def test_http_200_api_call_limit_retries_get_then_succeeds() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(200, json={"code": "ApiCallLimit", "message": "slow down"})
        return httpx.Response(200, json={"code": "0", "data": {}})

    result = make_client(handler, retries=1).call("/orders/get")

    assert result["code"] == "0"
    assert attempts == 2


def test_http_200_service_timeout_retries_get_then_raises_network_error() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(200, json={"code": "ServiceTimeout", "message": "temporary"})

    with pytest.raises(NetworkError, match="temporarily unavailable"):
        make_client(handler, retries=1).call("/orders/get")

    assert attempts == 2


@pytest.mark.parametrize(
    ("payload", "error_type"),
    [
        ({"code": "IllegalAccessToken", "message": "expired"}, AuthorizationError),
        ({"code": "InvalidSignature", "message": "bad sign"}, SignatureError),
    ],
)
def test_lazada_security_errors_are_typed(
    payload: dict[str, str], error_type: type[Exception]
) -> None:
    client = make_client(lambda request: httpx.Response(200, json=payload))

    with pytest.raises(error_type):
        client.call("/orders/get")


def test_business_error_preserves_safe_request_id() -> None:
    payload = {"code": "InvalidParameter", "message": "bad limit", "request_id": "req-1"}

    with pytest.raises(APIError) as error:
        make_client(lambda request: httpx.Response(200, json=payload)).call("/orders/get")

    assert error.value.code == "InvalidParameter"
    assert error.value.request_id == "req-1"


def test_business_error_redacts_known_credentials_and_sensitive_fields() -> None:
    payload = {
        "code": "InvalidParameter",
        "message": "access_token=access app_secret=secret code=authorization-code",
    }

    with pytest.raises(AuthorizationError) as error:
        make_client(lambda request: httpx.Response(200, json=payload)).call("/orders/get")

    rendered = str(error.value)
    for secret in ("access", "secret", "authorization-code"):
        assert secret not in rendered
    assert "***" in rendered


def test_non_json_response_is_rejected() -> None:
    client = make_client(lambda request: httpx.Response(200, text="<html>error</html>"))

    with pytest.raises(ResponseValidationError):
        client.call("/orders/get")
