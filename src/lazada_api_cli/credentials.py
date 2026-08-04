"""Windows Credential Manager storage through the keyring API."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from .errors import CredentialError
from .models import LAZADA_COUNTRIES, TokenSet


class PasswordBackend(Protocol):
    def set_password(self, service: str, username: str, password: str) -> None: ...

    def get_password(self, service: str, username: str) -> str | None: ...

    def delete_password(self, service: str, username: str) -> None: ...


class KeyringPasswordBackend:
    """Adapter that imports keyring only when the production backend is used."""

    def set_password(self, service: str, username: str, password: str) -> None:
        import keyring

        keyring.set_password(service, username, password)

    def get_password(self, service: str, username: str) -> str | None:
        import keyring

        return keyring.get_password(service, username)

    def delete_password(self, service: str, username: str) -> None:
        import keyring

        try:
            keyring.delete_password(service, username)
        except keyring.errors.PasswordDeleteError:
            return


@dataclass(frozen=True, slots=True)
class OAuthState:
    """Short-lived nonce used to validate an OAuth authorization callback."""

    value: str
    created_at: datetime


def _datetime(value: object, name: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError(f"{name} must include a timezone")
    return parsed


def token_set_to_dict(tokens: TokenSet) -> dict[str, object]:
    return {
        "access_token": tokens.access_token,
        "refresh_token": tokens.refresh_token,
        "expires_at": tokens.expires_at.isoformat(),
        "refresh_expires_at": (
            tokens.refresh_expires_at.isoformat() if tokens.refresh_expires_at else None
        ),
        "account": tokens.account,
        "country": tokens.country,
    }


def token_set_from_dict(value: object) -> TokenSet:
    if not isinstance(value, Mapping):
        raise ValueError("tokens must be an object")
    access_token = value.get("access_token")
    refresh_token = value.get("refresh_token")
    account = value.get("account")
    country = value.get("country", "th")
    if not isinstance(access_token, str) or not access_token:
        raise ValueError("access_token must be a non-empty string")
    if refresh_token is not None and not isinstance(refresh_token, str):
        raise ValueError("refresh_token must be a string")
    if account is not None and not isinstance(account, str):
        raise ValueError("account must be a string")
    if not isinstance(country, str) or country.lower() not in LAZADA_COUNTRIES:
        raise ValueError("country must be a non-empty string")
    refresh_expiry = value.get("refresh_expires_at")
    return TokenSet(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_at=_datetime(value.get("expires_at"), "expires_at"),
        refresh_expires_at=(
            _datetime(refresh_expiry, "refresh_expires_at") if refresh_expiry is not None else None
        ),
        account=account,
        country=country.lower(),
    )


class CredentialStore:
    """Keep application secrets and shop tokens in separate keyring entries."""

    def __init__(self, backend: PasswordBackend | None = None) -> None:
        self.backend = backend or KeyringPasswordBackend()

    def set_app_secret(self, alias: str, secret: str) -> None:
        if not secret:
            raise CredentialError("Application secret cannot be empty")
        self._set(f"lazada-api:app:{alias}", "app_secret", secret)

    def get_app_secret(self, alias: str) -> str:
        value = self._get(f"lazada-api:app:{alias}", "app_secret")
        if not value:
            raise CredentialError(f"Missing application secret for {alias}")
        return value

    def delete_app_secret(self, alias: str) -> None:
        self._delete_if_present(f"lazada-api:app:{alias}", "app_secret")

    def set_shop_tokens(self, alias: str, tokens: TokenSet) -> None:
        payload = json.dumps(token_set_to_dict(tokens), ensure_ascii=False, separators=(",", ":"))
        self._set(f"lazada-api:shop:{alias}", "tokens", payload)

    def get_shop_tokens(self, alias: str) -> TokenSet:
        tokens = self.find_shop_tokens(alias)
        if tokens is None:
            raise CredentialError(f"Missing tokens for shop {alias}")
        return tokens

    def find_shop_tokens(self, alias: str) -> TokenSet | None:
        value = self._get(f"lazada-api:shop:{alias}", "tokens")
        if not value:
            return None
        try:
            return token_set_from_dict(json.loads(value))
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise CredentialError(f"Stored tokens for {alias} are invalid") from exc

    def delete_shop_tokens(self, alias: str) -> None:
        self._delete_if_present(f"lazada-api:shop:{alias}", "tokens")

    def set_oauth_state(self, alias: str, state: OAuthState) -> None:
        if not state.value or state.created_at.tzinfo is None:
            raise CredentialError("OAuth state must include a value and timezone")
        payload = json.dumps(
            {"value": state.value, "created_at": state.created_at.isoformat()},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        self._set(f"lazada-api:oauth:{alias}", "state", payload)

    def get_oauth_state(self, alias: str) -> OAuthState:
        state = self.find_oauth_state(alias)
        if state is None:
            raise CredentialError(f"Missing OAuth state for shop {alias}")
        return state

    def find_oauth_state(self, alias: str) -> OAuthState | None:
        value = self._get(f"lazada-api:oauth:{alias}", "state")
        if not value:
            return None
        try:
            payload = json.loads(value)
            if not isinstance(payload, Mapping):
                raise ValueError("state must be an object")
            state_value = payload.get("value")
            if not isinstance(state_value, str) or not state_value:
                raise ValueError("state value must be a non-empty string")
            return OAuthState(
                value=state_value,
                created_at=_datetime(payload.get("created_at"), "created_at"),
            )
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise CredentialError(f"Stored OAuth state for {alias} is invalid") from exc

    def delete_oauth_state(self, alias: str) -> None:
        self._delete_if_present(f"lazada-api:oauth:{alias}", "state")

    def _delete_if_present(self, service: str, username: str) -> None:
        if self._get(service, username) is not None:
            try:
                self.backend.delete_password(service, username)
            except Exception as exc:
                raise CredentialError("Unable to access Windows credential storage") from exc

    def _get(self, service: str, username: str) -> str | None:
        try:
            return self.backend.get_password(service, username)
        except Exception as exc:
            raise CredentialError("Unable to access Windows credential storage") from exc

    def _set(self, service: str, username: str, password: str) -> None:
        try:
            self.backend.set_password(service, username, password)
        except Exception as exc:
            raise CredentialError("Unable to access Windows credential storage") from exc
