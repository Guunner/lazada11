from datetime import UTC, datetime, timedelta

import pytest

from lazada_api_cli.errors import AuthorizationError, ConfigurationError
from lazada_api_cli.models import AppConfig, ShopConfig, TokenSet, ToolConfig
from lazada_api_cli.runtime import Runtime

NOW = datetime(2026, 8, 4, 3, 0, tzinfo=UTC)


class StaticConfigStore:
    def __init__(self, config: ToolConfig) -> None:
        self.config = config

    def load(self) -> ToolConfig:
        return self.config


class MemoryCredentials:
    def __init__(self, token: TokenSet) -> None:
        self.token = token
        self.saved: TokenSet | None = None

    def get_app_secret(self, alias: str) -> str:
        assert alias == "primary"
        return "secret"

    def get_shop_tokens(self, alias: str) -> TokenSet:
        return self.token

    def set_shop_tokens(self, alias: str, tokens: TokenSet) -> None:
        assert alias in {"main", "secondary"}
        self.saved = tokens


class RefreshingOAuth:
    def __init__(self, replacement: TokenSet) -> None:
        self.replacement = replacement
        self.seen_refresh: str | None = None

    def refresh(self, refresh_token: str) -> TokenSet:
        self.seen_refresh = refresh_token
        return self.replacement


def config() -> ToolConfig:
    application = AppConfig("primary", "123", "https://localhost/callback")
    return ToolConfig(
        apps={"primary": application},
        shops={
            "main": ShopConfig("main", "primary"),
            "secondary": ShopConfig("secondary", "primary"),
        },
        default_shop="main",
        timeout=20,
        retries=2,
    )


def token(expires_in: timedelta, refresh_expires_in: timedelta) -> TokenSet:
    return TokenSet(
        access_token="old-access",
        refresh_token="old-refresh",
        expires_at=NOW + expires_in,
        refresh_expires_at=NOW + refresh_expires_in,
    )


def test_explicit_shop_overrides_default() -> None:
    runtime = Runtime(
        config_store=StaticConfigStore(config()),
        credentials=MemoryCredentials(token(timedelta(days=1), timedelta(days=30))),
        client_factory=lambda *args: args,
        oauth_factory=lambda app, secret: RefreshingOAuth(
            token(timedelta(days=1), timedelta(days=30))
        ),
        clock=lambda: NOW,
    )

    _, shop, app = runtime.resolve_shop("secondary")

    assert shop.alias == "secondary"
    assert app.alias == "primary"


def test_unknown_shop_is_configuration_error() -> None:
    runtime = Runtime(
        config_store=StaticConfigStore(config()),
        credentials=MemoryCredentials(token(timedelta(days=1), timedelta(days=30))),
        clock=lambda: NOW,
    )

    with pytest.raises(ConfigurationError, match="missing"):
        runtime.resolve_shop("missing")


def test_access_token_near_expiry_is_refreshed_and_persisted() -> None:
    current = token(timedelta(minutes=10), timedelta(days=30))
    replacement = TokenSet(
        access_token="new-access",
        refresh_token="new-refresh",
        expires_at=NOW + timedelta(days=7),
        refresh_expires_at=NOW + timedelta(days=30),
    )
    credentials = MemoryCredentials(current)
    oauth = RefreshingOAuth(replacement)
    captured: list[tuple[object, ...]] = []

    def client_factory(*args: object) -> object:
        captured.append(args)
        return object()

    runtime = Runtime(
        config_store=StaticConfigStore(config()),
        credentials=credentials,
        oauth_factory=lambda app, secret: oauth,
        client_factory=client_factory,
        clock=lambda: NOW,
    )

    runtime.client_for_shop("main")

    assert oauth.seen_refresh == "old-refresh"
    assert credentials.saved == replacement
    assert captured[0][2] == "new-access"


def test_expired_non_refreshable_token_requires_reauthorization() -> None:
    runtime = Runtime(
        config_store=StaticConfigStore(config()),
        credentials=MemoryCredentials(token(timedelta(minutes=-1), timedelta(minutes=-1))),
        clock=lambda: NOW,
    )

    with pytest.raises(AuthorizationError, match="renewed"):
        runtime.client_for_shop("main")
