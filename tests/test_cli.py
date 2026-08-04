from datetime import UTC, datetime, timedelta

from typer.testing import CliRunner

from lazada_api_cli import cli
from lazada_api_cli.credentials import CredentialStore
from lazada_api_cli.models import AppConfig, ShopConfig, TokenSet, ToolConfig


class MemoryConfigStore:
    def __init__(self, config: ToolConfig | None = None) -> None:
        self.config = config or ToolConfig()

    def load(self) -> ToolConfig:
        return self.config

    def save(self, config: ToolConfig) -> None:
        config.validate()
        self.config = config


class MemoryPasswordBackend:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def set_password(self, service: str, username: str, password: str) -> None:
        self.values[(service, username)] = password

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def delete_password(self, service: str, username: str) -> None:
        self.values.pop((service, username), None)


def configured_store() -> MemoryConfigStore:
    app = AppConfig("primary", "123456", "https://example.test/callback")
    shop = ShopConfig("main", "primary")
    return MemoryConfigStore(
        ToolConfig(
            apps={"primary": app},
            shops={"main": shop},
            default_shop="main",
        )
    )


def test_app_add_saves_nonsecret_config_and_keyring_secret(monkeypatch) -> None:
    config_store = MemoryConfigStore()
    credentials = CredentialStore(MemoryPasswordBackend())
    monkeypatch.setattr(cli, "make_config_store", lambda: config_store)
    monkeypatch.setattr(cli, "make_credentials", lambda: credentials)

    result = CliRunner().invoke(
        cli.app,
        [
            "app",
            "add",
            "primary",
            "--app-key",
            "123456",
            "--redirect-uri",
            "https://example.test/callback",
        ],
        input="top-secret\n",
    )

    assert result.exit_code == 0
    assert config_store.config.apps["primary"].app_key == "123456"
    assert credentials.get_app_secret("primary") == "top-secret"
    assert "top-secret" not in result.stdout


def test_app_secret_cannot_be_supplied_as_a_command_option() -> None:
    result = CliRunner().invoke(cli.app, ["app", "add", "--help"])

    assert result.exit_code == 0
    assert "--secret" not in result.stdout


def test_shop_add_can_set_default(monkeypatch) -> None:
    config_store = MemoryConfigStore(
        ToolConfig(apps={"primary": AppConfig("primary", "key", "https://cb.test")})
    )
    monkeypatch.setattr(cli, "make_config_store", lambda: config_store)

    result = CliRunner().invoke(cli.app, ["shop", "add", "main", "--app", "primary", "--default"])

    assert result.exit_code == 0
    assert config_store.config.shops["main"].app_alias == "primary"
    assert config_store.config.default_shop == "main"


def test_shop_use_changes_default(monkeypatch) -> None:
    config_store = configured_store()
    config_store.config.shops["backup"] = ShopConfig("backup", "primary")
    monkeypatch.setattr(cli, "make_config_store", lambda: config_store)

    result = CliRunner().invoke(cli.app, ["shop", "use", "backup"])

    assert result.exit_code == 0
    assert config_store.config.default_shop == "backup"


def test_auth_url_stores_random_state(monkeypatch) -> None:
    config_store = configured_store()
    credentials = CredentialStore(MemoryPasswordBackend())
    monkeypatch.setattr(cli, "make_config_store", lambda: config_store)
    monkeypatch.setattr(cli, "make_credentials", lambda: credentials)
    monkeypatch.setattr(cli.secrets, "token_urlsafe", lambda _size: "fixed-state")

    result = CliRunner().invoke(cli.app, ["auth", "url", "--shop", "main"])

    assert result.exit_code == 0
    assert "https://auth.lazada.com/oauth/authorize?" in result.stdout
    assert "state=fixed-state" in result.stdout
    assert credentials.get_oauth_state("main").value == "fixed-state"


def test_auth_exchange_rejects_mismatched_state_before_network(monkeypatch) -> None:
    config_store = configured_store()
    credentials = CredentialStore(MemoryPasswordBackend())
    credentials.set_oauth_state(
        "main",
        cli.OAuthState("expected", datetime(2026, 8, 4, tzinfo=UTC)),
    )
    monkeypatch.setattr(cli, "make_config_store", lambda: config_store)
    monkeypatch.setattr(cli, "make_credentials", lambda: credentials)

    class NeverOAuth:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("OAuth network client must not be created")

    monkeypatch.setattr(cli, "OAuthClient", NeverOAuth)
    monkeypatch.setattr(cli, "utc_now", lambda: datetime(2026, 8, 4, 0, 1, tzinfo=UTC))

    result = CliRunner().invoke(
        cli.app,
        ["auth", "exchange", "--shop", "main", "--code", "code", "--state", "wrong"],
    )

    assert result.exit_code == 1
    assert "state" in result.stderr.lower()


def test_auth_exchange_stores_tokens_and_consumes_state(monkeypatch) -> None:
    config_store = configured_store()
    credentials = CredentialStore(MemoryPasswordBackend())
    now = datetime(2026, 8, 4, tzinfo=UTC)
    credentials.set_app_secret("primary", "secret")
    credentials.set_oauth_state("main", cli.OAuthState("expected", now))
    expected = TokenSet(
        "access",
        "refresh",
        now + timedelta(days=1),
        now + timedelta(days=30),
        "seller@example.com",
    )
    monkeypatch.setattr(cli, "make_config_store", lambda: config_store)
    monkeypatch.setattr(cli, "make_credentials", lambda: credentials)
    monkeypatch.setattr(cli, "utc_now", lambda: now + timedelta(minutes=1))

    class FakeOAuth:
        def __init__(self, app_key: str, secret: str, *, timeout: float) -> None:
            assert (app_key, secret) == ("123456", "secret")
            assert timeout == 7.5

        def exchange_code(self, code: str) -> TokenSet:
            assert code == "code"
            return expected

    monkeypatch.setattr(cli, "OAuthClient", FakeOAuth)

    result = CliRunner().invoke(
        cli.app,
        [
            "--timeout",
            "7.5",
            "auth",
            "exchange",
            "--shop",
            "main",
            "--code",
            "code",
            "--state",
            "expected",
        ],
    )

    assert result.exit_code == 0
    assert credentials.get_shop_tokens("main") == expected
    assert credentials.backend.get_password("lazada-api:oauth:main", "state") is None


def test_auth_refresh_persists_latest_tokens(monkeypatch) -> None:
    config_store = configured_store()
    credentials = CredentialStore(MemoryPasswordBackend())
    now = datetime(2026, 8, 4, tzinfo=UTC)
    credentials.set_app_secret("primary", "secret")
    credentials.set_shop_tokens(
        "main",
        TokenSet(
            "old-access",
            "old-refresh",
            now + timedelta(minutes=5),
            now + timedelta(days=10),
        ),
    )
    replacement = TokenSet(
        "new-access",
        "new-refresh",
        now + timedelta(days=1),
        now + timedelta(days=10),
    )
    monkeypatch.setattr(cli, "make_config_store", lambda: config_store)
    monkeypatch.setattr(cli, "make_credentials", lambda: credentials)
    monkeypatch.setattr(cli, "utc_now", lambda: now)

    class FakeOAuth:
        def __init__(self, app_key: str, secret: str, *, timeout: float) -> None:
            assert (app_key, secret) == ("123456", "secret")
            assert timeout == 8.5

        def refresh(self, refresh_token: str) -> TokenSet:
            assert refresh_token == "old-refresh"
            return replacement

    monkeypatch.setattr(cli, "OAuthClient", FakeOAuth)

    result = CliRunner().invoke(cli.app, ["--timeout", "8.5", "auth", "refresh", "--shop", "main"])

    assert result.exit_code == 0
    assert credentials.get_shop_tokens("main") == replacement


def test_generic_call_parses_typed_json_values(monkeypatch) -> None:
    calls: list[tuple[str, dict[str, object], str]] = []

    class FakeClient:
        def call(self, path: str, params: dict[str, object], *, method: str) -> dict[str, object]:
            calls.append((path, params, method))
            return {"code": "0", "data": {"ok": True}}

    class FakeRuntime:
        def client_for_shop(self, alias: str | None = None) -> FakeClient:
            assert alias == "main"
            return FakeClient()

    monkeypatch.setattr(cli, "make_runtime", lambda: FakeRuntime())

    result = CliRunner().invoke(
        cli.app,
        [
            "call",
            "/orders/get",
            "--shop",
            "main",
            "--param",
            "limit=10",
            "--param",
            "ids=[1,2]",
            "--json",
        ],
    )

    assert result.exit_code == 0
    assert calls == [("/orders/get", {"limit": 10, "ids": [1, 2]}, "GET")]
    assert '"ok":true' in result.stdout


def test_generic_call_rejects_duplicate_parameters_before_network(monkeypatch) -> None:
    class NeverRuntime:
        def client_for_shop(self, alias: str | None = None) -> object:
            raise AssertionError("network runtime must not be used")

    monkeypatch.setattr(cli, "make_runtime", lambda: NeverRuntime())

    result = CliRunner().invoke(
        cli.app,
        ["call", "/orders/get", "--param", "limit=10", "--param", "limit=20"],
    )

    assert result.exit_code == 1
    assert "duplicate" in result.stderr.lower()


def test_root_help_lists_command_groups() -> None:
    result = CliRunner().invoke(cli.app, ["--help"])

    assert result.exit_code == 0
    for command in ("app", "shop", "auth", "orders", "products", "inventory", "call"):
        assert command in result.stdout
    assert "--timeout" in result.stdout
    assert "--debug" in result.stdout


def test_timeout_option_overrides_runtime_config_for_one_call(monkeypatch) -> None:
    seen_timeouts: list[float] = []
    config_store = configured_store()

    class FakeClient:
        def call(self, path: str, params: dict[str, object], *, method: str) -> dict[str, object]:
            return {"code": "0"}

    class CapturingRuntime:
        def __init__(
            self,
            *,
            config_store: object | None = None,
            oauth_factory: object | None = None,
        ) -> None:
            assert config_store is not None
            assert oauth_factory is not None
            seen_timeouts.append(config_store.load().timeout)

        def client_for_shop(self, alias: str | None = None) -> FakeClient:
            return FakeClient()

    monkeypatch.setattr(cli, "make_config_store", lambda: config_store)
    monkeypatch.setattr(cli, "Runtime", CapturingRuntime)

    result = CliRunner().invoke(cli.app, ["--timeout", "12.5", "call", "/seller/get", "--json"])

    assert result.exit_code == 0
    assert seen_timeouts == [12.5]


def test_debug_context_is_bounded_and_redacted(monkeypatch) -> None:
    class FailingRuntime:
        def client_for_shop(self, alias: str | None = None) -> object:
            raise cli.ConfigurationError("access_token=hidden code=secret-code " + "x" * 2000)

    monkeypatch.setattr(cli, "make_runtime", lambda: FailingRuntime())

    result = CliRunner().invoke(cli.app, ["--debug", "call", "/seller/get", "--json"])

    assert result.exit_code == 1
    assert "ConfigurationError" in result.stderr
    assert "hidden" not in result.stderr
    assert "secret-code" not in result.stderr
    assert len(result.stderr) < 2200


class FailingSaveConfigStore(MemoryConfigStore):
    def save(self, config: ToolConfig) -> None:
        raise OSError("disk unavailable")


def test_app_remove_restores_secret_if_config_save_fails(monkeypatch) -> None:
    application = AppConfig("primary", "key", "https://cb.test")
    config_store = FailingSaveConfigStore(ToolConfig(apps={"primary": application}))
    credentials = CredentialStore(MemoryPasswordBackend())
    credentials.set_app_secret("primary", "secret")
    monkeypatch.setattr(cli, "make_config_store", lambda: config_store)
    monkeypatch.setattr(cli, "make_credentials", lambda: credentials)

    result = CliRunner().invoke(cli.app, ["app", "remove", "primary"])

    assert result.exit_code == 1
    assert config_store.config.apps["primary"] == application
    assert credentials.get_app_secret("primary") == "secret"


def test_shop_remove_restores_tokens_and_state_if_config_save_fails(monkeypatch) -> None:
    config_store = configured_store()
    config_store = FailingSaveConfigStore(config_store.config)
    credentials = CredentialStore(MemoryPasswordBackend())
    now = datetime(2026, 8, 4, tzinfo=UTC)
    tokens = TokenSet(
        "access",
        "refresh",
        now + timedelta(days=1),
        now + timedelta(days=10),
    )
    state = cli.OAuthState("state", now)
    credentials.set_shop_tokens("main", tokens)
    credentials.set_oauth_state("main", state)
    monkeypatch.setattr(cli, "make_config_store", lambda: config_store)
    monkeypatch.setattr(cli, "make_credentials", lambda: credentials)

    result = CliRunner().invoke(cli.app, ["shop", "remove", "main"])

    assert result.exit_code == 1
    assert "main" in config_store.config.shops
    assert config_store.config.default_shop == "main"
    assert credentials.get_shop_tokens("main") == tokens
    assert credentials.get_oauth_state("main") == state
