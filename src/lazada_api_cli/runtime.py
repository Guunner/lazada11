"""Resolve configured applications and shops into authorized clients."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Protocol

from .client import LazadaClient
from .config import ConfigStore
from .credentials import CredentialStore
from .errors import AuthorizationError, ConfigurationError
from .models import AppConfig, ShopConfig, TokenSet, ToolConfig
from .oauth import OAuthClient


def utc_now() -> datetime:
    return datetime.now(UTC)


class ConfigLoader(Protocol):
    def load(self) -> ToolConfig: ...


class Credentials(Protocol):
    def get_app_secret(self, alias: str) -> str: ...

    def get_shop_tokens(self, alias: str) -> TokenSet: ...

    def set_shop_tokens(self, alias: str, tokens: TokenSet) -> None: ...


class TokenRefresher(Protocol):
    def refresh(self, refresh_token: str) -> TokenSet: ...


OAuthFactory = Callable[[AppConfig, str], TokenRefresher]
ClientFactory = Callable[[str, str, str, ToolConfig], object]


class Runtime:
    """Compose configuration, credentials, refresh, and business clients."""

    def __init__(
        self,
        *,
        config_store: ConfigLoader | None = None,
        credentials: Credentials | None = None,
        oauth_factory: OAuthFactory | None = None,
        client_factory: ClientFactory | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.config_store = config_store or ConfigStore()
        self.credentials = credentials or CredentialStore()
        self.clock = clock
        self.oauth_factory = oauth_factory or self._default_oauth_factory
        self.client_factory = client_factory or self._default_client_factory

    def _default_oauth_factory(self, app: AppConfig, secret: str) -> OAuthClient:
        return OAuthClient(app.app_key, secret, clock=self.clock)

    def _default_client_factory(
        self,
        app_key: str,
        secret: str,
        access_token: str,
        config: ToolConfig,
    ) -> LazadaClient:
        return LazadaClient(
            app_key,
            secret,
            access_token,
            timeout=config.timeout,
            retries=config.retries,
            clock=self.clock,
        )

    def resolve_shop(self, alias: str | None = None) -> tuple[ToolConfig, ShopConfig, AppConfig]:
        config = self.config_store.load()
        config.validate()
        selected = alias or config.default_shop
        if not selected or selected not in config.shops:
            label = selected or "default"
            raise ConfigurationError(f"Unknown or unselected shop: {label}")
        shop = config.shops[selected]
        try:
            app = config.apps[shop.app_alias]
        except KeyError as exc:
            raise ConfigurationError(
                f"Shop {shop.alias} references unknown application {shop.app_alias}"
            ) from exc
        return config, shop, app

    def client_for_shop(self, alias: str | None = None) -> object:
        config, shop, app = self.resolve_shop(alias)
        secret = self.credentials.get_app_secret(app.alias)
        tokens = self.credentials.get_shop_tokens(shop.alias)
        now = self.clock()
        if tokens.needs_refresh(now, timedelta(minutes=30)):
            if not tokens.can_refresh(now):
                raise AuthorizationError("Shop authorization must be renewed")
            refresher = self.oauth_factory(app, secret)
            tokens = refresher.refresh(tokens.refresh_token or "")
            self.credentials.set_shop_tokens(shop.alias, tokens)
        return self.client_factory(
            app.app_key,
            secret,
            tokens.access_token,
            config,
        )
