"""Inventory reads and explicit sellable-stock updates."""

import json
from collections.abc import Mapping

from ..errors import ConfigurationError
from . import LazadaCaller, positive_id


class InventoryAPI:
    def __init__(self, client: LazadaCaller) -> None:
        self.client = client

    def get_inventory(self, item_id: int) -> dict[str, object]:
        return self.client.call(
            "/product/item/get", {"item_id": positive_id(item_id)}, method="GET"
        )

    def update_sellable(self, payload: Mapping[str, object]) -> dict[str, object]:
        if not payload:
            raise ConfigurationError("Inventory payload cannot be empty")
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        return self.client.call(
            "/product/stock/sellable/update",
            {"payload": encoded},
            method="POST",
        )
