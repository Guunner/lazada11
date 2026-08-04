"""Secret-free TOML configuration storage."""

import json
import os
import tomllib
from collections.abc import Mapping
from pathlib import Path

from .errors import ConfigurationError
from .models import AppConfig, ShopConfig, ToolConfig


def _string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _encode_config(config: ToolConfig) -> str:
    lines = [f"timeout = {config.timeout}", f"retries = {config.retries}"]
    if config.default_shop is not None:
        lines.append(f"default_shop = {_string(config.default_shop)}")
    for alias in sorted(config.apps):
        app = config.apps[alias]
        lines.extend(
            [
                "",
                f"[apps.{_string(alias)}]",
                f"app_key = {_string(app.app_key)}",
                f"redirect_uri = {_string(app.redirect_uri)}",
            ]
        )
    for alias in sorted(config.shops):
        shop = config.shops[alias]
        lines.extend(
            [
                "",
                f"[shops.{_string(alias)}]",
                f"app_alias = {_string(shop.app_alias)}",
                f"country = {_string(shop.country)}",
            ]
        )
        if shop.account is not None:
            lines.append(f"account = {_string(shop.account)}")
    return "\n".join(lines) + "\n"


def _require_mapping(value: object, name: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ConfigurationError(f"{name} must be a TOML table")
    return value


def _require_string(value: object, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ConfigurationError(f"{name} must be a non-empty string")
    return value


def _decode_config(values: Mapping[str, object]) -> ToolConfig:
    apps: dict[str, AppConfig] = {}
    for alias, raw_app in _require_mapping(values.get("apps", {}), "apps").items():
        app = _require_mapping(raw_app, f"apps.{alias}")
        apps[alias] = AppConfig(
            alias=alias,
            app_key=_require_string(app.get("app_key"), f"apps.{alias}.app_key"),
            redirect_uri=_require_string(app.get("redirect_uri"), f"apps.{alias}.redirect_uri"),
        )

    shops: dict[str, ShopConfig] = {}
    for alias, raw_shop in _require_mapping(values.get("shops", {}), "shops").items():
        shop = _require_mapping(raw_shop, f"shops.{alias}")
        account = shop.get("account")
        if account is not None and not isinstance(account, str):
            raise ConfigurationError(f"shops.{alias}.account must be a string")
        shops[alias] = ShopConfig(
            alias=alias,
            app_alias=_require_string(shop.get("app_alias"), f"shops.{alias}.app_alias"),
            country=_require_string(shop.get("country", "th"), f"shops.{alias}.country"),
            account=account,
        )

    default_shop = values.get("default_shop")
    if default_shop is not None and not isinstance(default_shop, str):
        raise ConfigurationError("default_shop must be a string")
    timeout = values.get("timeout", 30.0)
    retries = values.get("retries", 3)
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool):
        raise ConfigurationError("timeout must be numeric")
    if not isinstance(retries, int) or isinstance(retries, bool):
        raise ConfigurationError("retries must be an integer")
    config = ToolConfig(
        apps=apps,
        shops=shops,
        default_shop=default_shop,
        timeout=float(timeout),
        retries=retries,
    )
    config.validate()
    return config


class ConfigStore:
    """Load and atomically save non-sensitive tool configuration."""

    def __init__(self, path: Path | None = None) -> None:
        app_data = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        self.path = path or app_data / "lazada-api" / "config.toml"

    def load(self, env: Mapping[str, str] | None = None) -> ToolConfig:
        try:
            values = (
                tomllib.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
            )
        except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
            raise ConfigurationError("Unable to read configuration TOML") from exc
        config = _decode_config(values)
        source = os.environ if env is None else env
        try:
            if "LAZADA_API_TIMEOUT" in source:
                config.timeout = float(source["LAZADA_API_TIMEOUT"])
            if "LAZADA_API_RETRIES" in source:
                config.retries = int(source["LAZADA_API_RETRIES"])
            if "LAZADA_API_SHOP" in source:
                config.default_shop = source["LAZADA_API_SHOP"]
        except ValueError as exc:
            raise ConfigurationError("Invalid Lazada environment variable") from exc
        config.validate()
        return config

    def save(self, config: ToolConfig) -> None:
        config.validate()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".toml.tmp")
        try:
            temporary.write_text(_encode_config(config), encoding="utf-8", newline="\n")
            temporary.replace(self.path)
        except OSError as exc:
            raise ConfigurationError("Unable to save configuration TOML") from exc
