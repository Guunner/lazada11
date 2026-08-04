from datetime import UTC, datetime, timedelta

import pytest

from lazada_api_cli.credentials import CredentialStore, OAuthState
from lazada_api_cli.errors import CredentialError
from lazada_api_cli.models import TokenSet


class MemoryPasswordBackend:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def set_password(self, service: str, username: str, password: str) -> None:
        self.values[(service, username)] = password

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def delete_password(self, service: str, username: str) -> None:
        self.values.pop((service, username), None)


def token_set() -> TokenSet:
    now = datetime(2026, 8, 4, tzinfo=UTC)
    return TokenSet(
        access_token="access",
        refresh_token="refresh",
        expires_at=now + timedelta(days=1),
        refresh_expires_at=now + timedelta(days=30),
        account="seller@example.com",
    )


def test_credentials_separate_app_secret_from_shop_tokens() -> None:
    backend = MemoryPasswordBackend()
    store = CredentialStore(backend)

    store.set_app_secret("primary", "secret")
    store.set_shop_tokens("main", token_set())

    assert store.get_app_secret("primary") == "secret"
    assert store.get_shop_tokens("main") == token_set()
    assert ("lazada-api:app:primary", "app_secret") in backend.values
    assert ("lazada-api:shop:main", "tokens") in backend.values


def test_missing_secret_raises_safe_error() -> None:
    store = CredentialStore(MemoryPasswordBackend())

    with pytest.raises(CredentialError, match="primary"):
        store.get_app_secret("primary")


def test_malformed_token_json_is_rejected_without_echoing_value() -> None:
    backend = MemoryPasswordBackend()
    backend.set_password("lazada-api:shop:main", "tokens", "not-json-secret")
    store = CredentialStore(backend)

    with pytest.raises(CredentialError, match="main") as error:
        store.get_shop_tokens("main")

    assert "not-json-secret" not in str(error.value)


def test_delete_is_idempotent() -> None:
    store = CredentialStore(MemoryPasswordBackend())

    store.delete_app_secret("missing")
    store.delete_shop_tokens("missing")


def test_oauth_state_round_trips_in_its_own_keyring_entry() -> None:
    backend = MemoryPasswordBackend()
    store = CredentialStore(backend)
    created_at = datetime(2026, 8, 4, 12, 30, tzinfo=UTC)

    store.set_oauth_state("main", OAuthState(value="random-state", created_at=created_at))

    assert store.get_oauth_state("main") == OAuthState(value="random-state", created_at=created_at)
    assert ("lazada-api:oauth:main", "state") in backend.values


def test_missing_or_malformed_oauth_state_is_rejected_safely() -> None:
    backend = MemoryPasswordBackend()
    store = CredentialStore(backend)

    with pytest.raises(CredentialError, match="main"):
        store.get_oauth_state("main")

    backend.set_password("lazada-api:oauth:main", "state", "not-json-secret")
    with pytest.raises(CredentialError, match="main") as error:
        store.get_oauth_state("main")

    assert "not-json-secret" not in str(error.value)


def test_delete_oauth_state_is_idempotent() -> None:
    store = CredentialStore(MemoryPasswordBackend())

    store.delete_oauth_state("missing")


class RaisingPasswordBackend:
    def set_password(self, service: str, username: str, password: str) -> None:
        raise RuntimeError("backend-secret-detail")

    def get_password(self, service: str, username: str) -> str | None:
        raise RuntimeError("backend-secret-detail")

    def delete_password(self, service: str, username: str) -> None:
        raise RuntimeError("backend-secret-detail")


@pytest.mark.parametrize("operation", ["set", "get", "delete"])
def test_backend_failures_become_safe_credential_errors(operation: str) -> None:
    store = CredentialStore(RaisingPasswordBackend())

    with pytest.raises(CredentialError, match="credential storage") as error:
        if operation == "set":
            store.set_app_secret("primary", "secret")
        elif operation == "get":
            store.get_app_secret("primary")
        else:
            store.delete_app_secret("primary")

    assert "backend-secret-detail" not in str(error.value)
