from datetime import UTC, datetime, timedelta

import pytest

from lazada_api_cli.errors import ConfigurationError
from lazada_api_cli.models import ShopConfig, TokenSet, ToolConfig


def test_tool_config_rejects_shop_with_unknown_app() -> None:
    config = ToolConfig(
        apps={},
        shops={"main": ShopConfig(alias="main", app_alias="primary")},
    )

    with pytest.raises(ConfigurationError, match="primary"):
        config.validate()


def test_token_set_marks_access_token_due_for_refresh() -> None:
    now = datetime(2026, 8, 4, tzinfo=UTC)
    token = TokenSet(
        access_token="access",
        refresh_token="refresh",
        expires_at=now + timedelta(minutes=20),
        refresh_expires_at=now + timedelta(days=10),
    )

    assert token.needs_refresh(now, refresh_margin=timedelta(minutes=30))
    assert token.can_refresh(now)
