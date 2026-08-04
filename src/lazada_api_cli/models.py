"""Domain models shared by configuration, OAuth, and runtime modules."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .errors import ConfigurationError

Clock = Callable[[], datetime]
LAZADA_COUNTRIES = frozenset({"th", "sg", "my", "id", "ph", "vn", "cb"})


@dataclass(frozen=True, slots=True)
class AppConfig:
    alias: str
    app_key: str
    redirect_uri: str


@dataclass(frozen=True, slots=True)
class ShopConfig:
    alias: str
    app_alias: str
    country: str = "th"
    account: str | None = None


@dataclass(frozen=True, slots=True)
class TokenSet:
    access_token: str
    refresh_token: str | None
    expires_at: datetime
    refresh_expires_at: datetime | None
    account: str | None = None
    country: str = "th"

    def needs_refresh(self, now: datetime, refresh_margin: timedelta) -> bool:
        return now + refresh_margin >= self.expires_at

    def can_refresh(self, now: datetime) -> bool:
        return bool(
            self.refresh_token and self.refresh_expires_at and now < self.refresh_expires_at
        )


@dataclass(slots=True)
class ToolConfig:
    apps: dict[str, AppConfig] = field(default_factory=dict)
    shops: dict[str, ShopConfig] = field(default_factory=dict)
    default_shop: str | None = None
    timeout: float = 30.0
    retries: int = 3

    def validate(self) -> None:
        if not 0.1 <= self.timeout <= 300:
            raise ConfigurationError("timeout must be between 0.1 and 300 seconds")
        if not 0 <= self.retries <= 10:
            raise ConfigurationError("retries must be between 0 and 10")
        for alias, app in self.apps.items():
            if alias != app.alias:
                raise ConfigurationError(f"Application alias mismatch: {alias}")
        for alias, shop in self.shops.items():
            if alias != shop.alias:
                raise ConfigurationError(f"Shop alias mismatch: {alias}")
            if shop.country != "th":
                raise ConfigurationError("Only Lazada Thailand shops are supported")
            if shop.app_alias not in self.apps:
                raise ConfigurationError(
                    f"Shop {shop.alias} references unknown application {shop.app_alias}"
                )
        if self.default_shop is not None and self.default_shop not in self.shops:
            raise ConfigurationError(f"Unknown default shop: {self.default_shop}")
