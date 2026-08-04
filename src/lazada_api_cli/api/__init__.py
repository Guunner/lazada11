"""Thin convenience wrappers around Lazada Open Platform paths."""

from collections.abc import Mapping
from typing import Protocol

from ..errors import ConfigurationError


class LazadaCaller(Protocol):
    def call(
        self,
        path: str,
        params: Mapping[str, object] | None = None,
        *,
        method: str = "GET",
    ) -> dict[str, object]: ...


def positive_id(value: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ConfigurationError("ID must be a positive integer")
    return value


def validate_pagination(filters: Mapping[str, object], *, max_limit: int = 500) -> None:
    limit = filters.get("limit")
    if limit is not None and (
        not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= max_limit
    ):
        raise ConfigurationError(f"limit must be an integer between 1 and {max_limit}")
    offset = filters.get("offset")
    if offset is not None and (
        not isinstance(offset, int) or isinstance(offset, bool) or offset < 0
    ):
        raise ConfigurationError("offset must be a non-negative integer")
