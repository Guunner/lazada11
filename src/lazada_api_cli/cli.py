"""Command-line interface for configured Lazada Thailand seller accounts."""

import hmac
import json
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.table import Table

from .api.inventory import InventoryAPI
from .api.orders import OrdersAPI
from .api.products import ProductsAPI
from .config import ConfigStore
from .credentials import CredentialStore, OAuthState
from .errors import ConfigurationError, CredentialError, LazadaError
from .models import AppConfig, ShopConfig, ToolConfig
from .oauth import OAuthClient, build_authorization_url
from .redaction import redact_message
from .runtime import Runtime

ALIAS_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
OAUTH_STATE_LIFETIME = timedelta(minutes=10)

app = typer.Typer(
    name="lazada-api",
    help="可配置的 Lazada Thailand Open Platform 命令行客户端。",
    no_args_is_help=True,
)
application_group = typer.Typer(help="管理 Lazada 应用配置。", no_args_is_help=True)
shop_group = typer.Typer(help="管理店铺和默认店铺。", no_args_is_help=True)
auth_group = typer.Typer(help="完成卖家 OAuth 授权。", no_args_is_help=True)
orders_group = typer.Typer(help="查询订单。", no_args_is_help=True)
products_group = typer.Typer(help="查询商品。", no_args_is_help=True)
inventory_group = typer.Typer(help="读取或更新库存。", no_args_is_help=True)

app.add_typer(application_group, name="app")
app.add_typer(shop_group, name="shop")
app.add_typer(auth_group, name="auth")
app.add_typer(orders_group, name="orders")
app.add_typer(products_group, name="products")
app.add_typer(inventory_group, name="inventory")

console = Console()
error_console = Console(stderr=True)


@dataclass(frozen=True, slots=True)
class CliSettings:
    timeout: float | None = None
    debug: bool = False


_CLI_SETTINGS = CliSettings()


class TimeoutConfigLoader:
    def __init__(self, store: ConfigStore, timeout: float) -> None:
        self.store = store
        self.timeout = timeout

    def load(self) -> ToolConfig:
        config = replace(self.store.load(), timeout=self.timeout)
        config.validate()
        return config


def _settings() -> CliSettings:
    return _CLI_SETTINGS


@app.callback()
def root_options(
    context: typer.Context,
    timeout: Annotated[float | None, typer.Option("--timeout", help="覆盖本次请求超时秒数")] = None,
    debug: Annotated[bool, typer.Option("--debug", help="显示脱敏技术上下文")] = False,
) -> None:
    global _CLI_SETTINGS
    if timeout is not None and not 0.1 <= timeout <= 300:
        raise typer.BadParameter("timeout must be between 0.1 and 300 seconds")
    _CLI_SETTINGS = CliSettings(timeout=timeout, debug=debug)
    context.obj = _CLI_SETTINGS


def utc_now() -> datetime:
    return datetime.now(UTC)


def make_config_store() -> ConfigStore:
    return ConfigStore()


def make_credentials() -> CredentialStore:
    return CredentialStore()


def make_oauth_client(app_key: str, secret: str) -> OAuthClient:
    return OAuthClient(app_key, secret, timeout=_settings().timeout or 30.0)


def make_runtime() -> Runtime:
    settings = _settings()
    if settings.timeout is None:
        return Runtime()
    return Runtime(
        config_store=TimeoutConfigLoader(make_config_store(), settings.timeout),
        oauth_factory=lambda application, secret: OAuthClient(
            application.app_key,
            secret,
            timeout=settings.timeout or 30.0,
        ),
    )


def _validate_alias(alias: str) -> str:
    if not ALIAS_PATTERN.fullmatch(alias):
        raise ConfigurationError(
            "Alias must use lowercase letters, digits, and hyphens (1-63 characters)"
        )
    return alias


def _emit(payload: object, as_json: bool = False) -> None:
    if as_json:
        typer.echo(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        return
    if not isinstance(payload, (dict, list)):
        typer.echo(payload)
        return
    table = Table(show_header=True, header_style="bold cyan")
    if isinstance(payload, dict):
        table.add_column("字段")
        table.add_column("值")
        for key, value in payload.items():
            rendered = (
                json.dumps(value, ensure_ascii=False)
                if isinstance(value, (dict, list))
                else str(value)
            )
            table.add_row(str(key), rendered)
    elif payload and all(isinstance(item, dict) for item in payload):
        columns = list(dict.fromkeys(key for item in payload for key in item))
        for column in columns:
            table.add_column(str(column))
        for item in payload:
            table.add_row(*(str(item.get(column, "")) for column in columns))
    else:
        table.add_column("值")
        for item in payload:
            table.add_row(str(item))
    console.print(table)


def _execute(action: Callable[[], Any]) -> Any:
    try:
        return action()
    except (LazadaError, ValueError, OSError, json.JSONDecodeError) as exc:
        message = redact_message(str(exc))
        error_console.print(f"错误：{message}")
        if _settings().debug:
            error_console.print(
                f"上下文：{type(exc).__name__}: {redact_message(str(exc), limit=1000)}"
            )
        raise typer.Exit(code=1) from None


def _configured_shop(
    store: ConfigStore, alias: str | None
) -> tuple[ToolConfig, ShopConfig, AppConfig]:
    config = store.load()
    selected = alias or config.default_shop
    if not selected or selected not in config.shops:
        raise ConfigurationError(f"Unknown or unselected shop: {selected or 'default'}")
    shop = config.shops[selected]
    try:
        application = config.apps[shop.app_alias]
    except KeyError as exc:
        raise ConfigurationError(
            f"Shop {shop.alias} references unknown application {shop.app_alias}"
        ) from exc
    return config, shop, application


def _decode_value(value: str) -> object:
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value


def _parse_params(values: list[str], data_json: str | None = None) -> dict[str, object]:
    params: dict[str, object] = {}
    if data_json:
        decoded = json.loads(data_json)
        if not isinstance(decoded, dict):
            raise ConfigurationError("--data-json must be a JSON object")
        params.update(decoded)
    for item in values:
        if "=" not in item:
            raise ConfigurationError("Each --param must use key=value")
        key, value = item.split("=", 1)
        if not key:
            raise ConfigurationError("Parameter key cannot be empty")
        if key in params:
            raise ConfigurationError(f"Duplicate parameter: {key}")
        params[key] = _decode_value(value)
    return params


@application_group.command("add")
def app_add(
    alias: Annotated[str, typer.Argument(help="应用别名，例如 primary")],
    app_key: Annotated[str, typer.Option("--app-key", help="Lazada App Key")],
    redirect_uri: Annotated[str, typer.Option("--redirect-uri", help="已登记的 OAuth 回调地址")],
) -> None:
    def action() -> None:
        safe_alias = _validate_alias(alias)
        if not app_key or not redirect_uri:
            raise ConfigurationError("App key and redirect URI are required")
        store = make_config_store()
        credentials = make_credentials()
        config = store.load()
        if safe_alias in config.apps:
            raise ConfigurationError(f"Application already exists: {safe_alias}")
        secret = typer.prompt("App Secret", hide_input=True)
        config.apps[safe_alias] = AppConfig(safe_alias, app_key, redirect_uri)
        credentials.set_app_secret(safe_alias, secret)
        try:
            store.save(config)
        except Exception:
            credentials.delete_app_secret(safe_alias)
            raise
        _emit({"application": safe_alias, "saved": True})

    _execute(action)


@application_group.command("list")
def app_list(
    as_json: Annotated[bool, typer.Option("--json", help="输出机器可读 JSON")] = False,
) -> None:
    def action() -> None:
        config = make_config_store().load()
        payload = [
            {
                "alias": item.alias,
                "app_key": item.app_key,
                "redirect_uri": item.redirect_uri,
            }
            for item in sorted(config.apps.values(), key=lambda value: value.alias)
        ]
        _emit(payload, as_json)

    _execute(action)


@application_group.command("remove")
def app_remove(alias: str) -> None:
    def action() -> None:
        store = make_config_store()
        config = store.load()
        if alias not in config.apps:
            raise ConfigurationError(f"Unknown application: {alias}")
        references = [shop.alias for shop in config.shops.values() if shop.app_alias == alias]
        if references:
            raise ConfigurationError(f"Application is still used by shops: {', '.join(references)}")
        credentials = make_credentials()
        secret = credentials.get_app_secret(alias)
        credentials.delete_app_secret(alias)
        removed = config.apps.pop(alias)
        try:
            store.save(config)
        except Exception:
            config.apps[alias] = removed
            credentials.set_app_secret(alias, secret)
            raise
        _emit({"application": alias, "removed": True})

    _execute(action)


@shop_group.command("add")
def shop_add(
    alias: Annotated[str, typer.Argument(help="店铺别名，例如 main")],
    app_alias: Annotated[str, typer.Option("--app", help="关联的应用别名")],
    account: Annotated[str | None, typer.Option("--account", help="可选账号备注")] = None,
    make_default: Annotated[bool, typer.Option("--default", help="同时设为默认店铺")] = False,
) -> None:
    def action() -> None:
        safe_alias = _validate_alias(alias)
        store = make_config_store()
        config = store.load()
        if safe_alias in config.shops:
            raise ConfigurationError(f"Shop already exists: {safe_alias}")
        if app_alias not in config.apps:
            raise ConfigurationError(f"Unknown application: {app_alias}")
        config.shops[safe_alias] = ShopConfig(
            alias=safe_alias,
            app_alias=app_alias,
            country="th",
            account=account,
        )
        if make_default or config.default_shop is None:
            config.default_shop = safe_alias
        store.save(config)
        _emit({"shop": safe_alias, "default": config.default_shop == safe_alias})

    _execute(action)


@shop_group.command("list")
def shop_list(
    as_json: Annotated[bool, typer.Option("--json", help="输出机器可读 JSON")] = False,
) -> None:
    def action() -> None:
        config = make_config_store().load()
        payload = [
            {
                "alias": item.alias,
                "application": item.app_alias,
                "country": item.country,
                "account": item.account,
                "default": item.alias == config.default_shop,
            }
            for item in sorted(config.shops.values(), key=lambda value: value.alias)
        ]
        _emit(payload, as_json)

    _execute(action)


@shop_group.command("use")
@shop_group.command("default", hidden=True)
def shop_default(alias: str) -> None:
    def action() -> None:
        store = make_config_store()
        config = store.load()
        if alias not in config.shops:
            raise ConfigurationError(f"Unknown shop: {alias}")
        config.default_shop = alias
        store.save(config)
        _emit({"default_shop": alias})

    _execute(action)


@shop_group.command("remove")
def shop_remove(alias: str) -> None:
    def action() -> None:
        store = make_config_store()
        config = store.load()
        if alias not in config.shops:
            raise ConfigurationError(f"Unknown shop: {alias}")
        credentials = make_credentials()
        state = credentials.find_oauth_state(alias)
        tokens = credentials.find_shop_tokens(alias)
        credentials.delete_oauth_state(alias)
        credentials.delete_shop_tokens(alias)
        removed = config.shops.pop(alias)
        previous_default = config.default_shop
        if config.default_shop == alias:
            config.default_shop = None
        try:
            store.save(config)
        except Exception:
            config.shops[alias] = removed
            config.default_shop = previous_default
            if tokens is not None:
                credentials.set_shop_tokens(alias, tokens)
            if state is not None:
                credentials.set_oauth_state(alias, state)
            raise
        _emit({"shop": alias, "removed": True})

    _execute(action)


@auth_group.command("url")
def auth_url(
    shop_alias: Annotated[str | None, typer.Option("--shop", help="店铺别名")] = None,
) -> None:
    def action() -> None:
        _, shop, application = _configured_shop(make_config_store(), shop_alias)
        state = secrets.token_urlsafe(32)
        make_credentials().set_oauth_state(shop.alias, OAuthState(state, utc_now()))
        _emit(build_authorization_url(application.app_key, application.redirect_uri, state))

    _execute(action)


@auth_group.command("exchange")
def auth_exchange(
    code: Annotated[str, typer.Option("--code", help="回调中的授权码")],
    state: Annotated[str, typer.Option("--state", help="回调中的 state")],
    shop_alias: Annotated[str | None, typer.Option("--shop", help="店铺别名")] = None,
) -> None:
    def action() -> None:
        _, shop, application = _configured_shop(make_config_store(), shop_alias)
        credentials = make_credentials()
        expected = credentials.get_oauth_state(shop.alias)
        now = utc_now()
        if now - expected.created_at > OAUTH_STATE_LIFETIME:
            credentials.delete_oauth_state(shop.alias)
            raise CredentialError("OAuth state has expired; generate a new URL")
        if not hmac.compare_digest(expected.value, state):
            raise CredentialError("OAuth state does not match")
        secret = credentials.get_app_secret(application.alias)
        tokens = make_oauth_client(application.app_key, secret).exchange_code(code)
        credentials.set_shop_tokens(shop.alias, tokens)
        credentials.delete_oauth_state(shop.alias)
        _emit({"shop": shop.alias, "authorized": True, "account": tokens.account})

    _execute(action)


@auth_group.command("status")
def auth_status(
    shop_alias: Annotated[str | None, typer.Option("--shop", help="店铺别名")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="输出机器可读 JSON")] = False,
) -> None:
    def action() -> None:
        _, shop, _ = _configured_shop(make_config_store(), shop_alias)
        tokens = make_credentials().get_shop_tokens(shop.alias)
        now = utc_now()
        _emit(
            {
                "shop": shop.alias,
                "authorized": now < tokens.expires_at,
                "access_expires_at": tokens.expires_at.isoformat(),
                "refresh_expires_at": (
                    tokens.refresh_expires_at.isoformat() if tokens.refresh_expires_at else None
                ),
                "account": tokens.account,
            },
            as_json,
        )

    _execute(action)


@auth_group.command("refresh")
def auth_refresh(
    shop_alias: Annotated[str | None, typer.Option("--shop", help="店铺别名")] = None,
) -> None:
    def action() -> None:
        _, shop, application = _configured_shop(make_config_store(), shop_alias)
        credentials = make_credentials()
        tokens = credentials.get_shop_tokens(shop.alias)
        now = utc_now()
        if not tokens.can_refresh(now):
            raise CredentialError("Refresh token is unavailable or expired")
        secret = credentials.get_app_secret(application.alias)
        replacement = make_oauth_client(application.app_key, secret).refresh(
            tokens.refresh_token or ""
        )
        credentials.set_shop_tokens(shop.alias, replacement)
        _emit({"shop": shop.alias, "refreshed": True})

    _execute(action)


@orders_group.command("list")
def orders_list(
    params: Annotated[list[str] | None, typer.Option("--param", help="筛选项 key=value")] = None,
    shop_alias: Annotated[str | None, typer.Option("--shop", help="店铺别名")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="输出机器可读 JSON")] = False,
) -> None:
    def action() -> None:
        filters = _parse_params(params or [])
        client = make_runtime().client_for_shop(shop_alias)
        _emit(OrdersAPI(client).list_orders(**filters), as_json)

    _execute(action)


@orders_group.command("get")
def orders_get(
    order_id: int,
    shop_alias: Annotated[str | None, typer.Option("--shop")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    _execute(
        lambda: _emit(
            OrdersAPI(make_runtime().client_for_shop(shop_alias)).get_order(order_id),
            as_json,
        )
    )


@orders_group.command("items")
def order_items(
    order_id: int,
    shop_alias: Annotated[str | None, typer.Option("--shop")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    _execute(
        lambda: _emit(
            OrdersAPI(make_runtime().client_for_shop(shop_alias)).get_order_items(order_id),
            as_json,
        )
    )


@products_group.command("list")
def products_list(
    params: Annotated[list[str] | None, typer.Option("--param", help="筛选项 key=value")] = None,
    shop_alias: Annotated[str | None, typer.Option("--shop")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    def action() -> None:
        filters = _parse_params(params or [])
        client = make_runtime().client_for_shop(shop_alias)
        _emit(ProductsAPI(client).list_products(**filters), as_json)

    _execute(action)


@products_group.command("get")
def products_get(
    item_id: int,
    shop_alias: Annotated[str | None, typer.Option("--shop")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    _execute(
        lambda: _emit(
            ProductsAPI(make_runtime().client_for_shop(shop_alias)).get_product(item_id),
            as_json,
        )
    )


@inventory_group.command("get")
def inventory_get(
    item_id: int,
    shop_alias: Annotated[str | None, typer.Option("--shop")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    _execute(
        lambda: _emit(
            InventoryAPI(make_runtime().client_for_shop(shop_alias)).get_inventory(item_id),
            as_json,
        )
    )


@inventory_group.command("update")
def inventory_update(
    data_json: Annotated[str | None, typer.Option("--data-json", help="更新请求 JSON 对象")] = None,
    data_file: Annotated[Path | None, typer.Option("--data-file", help="UTF-8 JSON 文件")] = None,
    shop_alias: Annotated[str | None, typer.Option("--shop")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    def action() -> None:
        if bool(data_json) == bool(data_file):
            raise ConfigurationError("Provide exactly one of --data-json or --data-file")
        source = data_json if data_json is not None else data_file.read_text(encoding="utf-8")
        payload = json.loads(source)
        if not isinstance(payload, dict):
            raise ConfigurationError("Inventory data must be a JSON object")
        client = make_runtime().client_for_shop(shop_alias)
        _emit(InventoryAPI(client).update_sellable(payload), as_json)

    _execute(action)


@app.command("call")
def call_endpoint(
    path: Annotated[str, typer.Argument(help="Open Platform API path，例如 /orders/get")],
    method: Annotated[str, typer.Option("--method", help="GET 或 POST")] = "GET",
    params: Annotated[list[str] | None, typer.Option("--param", help="参数 key=value")] = None,
    data_json: Annotated[str | None, typer.Option("--data-json", help="附加 JSON 对象参数")] = None,
    shop_alias: Annotated[str | None, typer.Option("--shop", help="店铺别名")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="输出机器可读 JSON")] = False,
) -> None:
    def action() -> None:
        request_method = method.upper()
        if request_method not in {"GET", "POST"}:
            raise ConfigurationError("HTTP method must be GET or POST")
        request_params = _parse_params(params or [], data_json)
        client = make_runtime().client_for_shop(shop_alias)
        result = client.call(
            path,
            request_params,
            method=request_method,
        )
        _emit(result, as_json)

    _execute(action)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
