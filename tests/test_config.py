from pathlib import Path

import pytest

from lazada_api_cli.config import ConfigStore
from lazada_api_cli.errors import ConfigurationError
from lazada_api_cli.models import AppConfig, ShopConfig, ToolConfig


def sample_config() -> ToolConfig:
    return ToolConfig(
        apps={
            "primary-app": AppConfig(
                alias="primary-app",
                app_key="123",
                redirect_uri="https://localhost/callback?a=1",
            )
        },
        shops={
            "main-shop": ShopConfig(
                alias="main-shop",
                app_alias="primary-app",
                account="seller@example.com",
            )
        },
        default_shop="main-shop",
        timeout=22.5,
        retries=2,
    )


def test_config_round_trip_excludes_secrets(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    config = sample_config()

    ConfigStore(path).save(config)

    assert ConfigStore(path).load() == config
    text = path.read_text(encoding="utf-8")
    assert "app_secret" not in text
    assert "access_token" not in text
    assert "refresh_token" not in text


def test_environment_overrides_file_runtime_values(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.toml")
    store.save(sample_config())

    loaded = store.load(
        env={
            "LAZADA_API_TIMEOUT": "12.5",
            "LAZADA_API_RETRIES": "1",
            "LAZADA_API_SHOP": "main-shop",
        }
    )

    assert loaded.timeout == 12.5
    assert loaded.retries == 1
    assert loaded.default_shop == "main-shop"


def test_malformed_toml_raises_configuration_error(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text("[apps\ninvalid", encoding="utf-8")

    with pytest.raises(ConfigurationError, match="TOML"):
        ConfigStore(path).load()
