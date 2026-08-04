import pytest

from lazada_api_cli.errors import ConfigurationError
from lazada_api_cli.signing import sign_request, validate_api_path


def test_sign_request_matches_fixed_hmac_sha256_vector() -> None:
    params = {
        "app_key": "123456",
        "access_token": "test",
        "timestamp": "1517820392000",
        "sign_method": "sha256",
        "order_id": "1234",
    }

    assert sign_request("/order/get", params, "helloworld") == (
        "4190D32361CFB9581350222F345CB77F3B19F0E31D162316848A2C1FFD5FAB4A"
    )


def test_sign_request_serializes_structured_values_as_compact_unicode_json() -> None:
    first = sign_request("/example", {"payload": {"name": "泰国", "active": True}}, "secret")
    second = sign_request("/example", {"payload": '{"name":"泰国","active":true}'}, "secret")

    assert first == second


@pytest.mark.parametrize(
    "path",
    ["https://evil.test/x", "//evil.test/x", "/../secret", "/x\\y", "/x\nheader"],
)
def test_validate_api_path_rejects_host_escape_and_control_characters(path: str) -> None:
    with pytest.raises(ConfigurationError):
        validate_api_path(path)


def test_validate_api_path_accepts_official_style_path() -> None:
    assert validate_api_path("/orders/get") == "/orders/get"
