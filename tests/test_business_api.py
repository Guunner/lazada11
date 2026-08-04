import json
from collections.abc import Mapping

import pytest

from lazada_api_cli.api.inventory import InventoryAPI
from lazada_api_cli.api.orders import OrdersAPI
from lazada_api_cli.api.products import ProductsAPI
from lazada_api_cli.errors import ConfigurationError


class RecordingClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Mapping[str, object] | None, str]] = []

    def call(
        self,
        path: str,
        params: Mapping[str, object] | None = None,
        *,
        method: str = "GET",
    ) -> dict[str, object]:
        self.calls.append((path, params, method))
        return {"code": "0"}


def test_order_paths_and_parameters() -> None:
    client = RecordingClient()
    orders = OrdersAPI(client)

    orders.list_orders(status="all", limit=20)
    orders.get_order(1001)
    orders.get_order_items(1001)

    assert client.calls == [
        ("/orders/get", {"status": "all", "limit": 20}, "GET"),
        ("/order/get", {"order_id": 1001}, "GET"),
        ("/order/items/get", {"order_id": 1001}, "GET"),
    ]


def test_product_paths_and_parameters() -> None:
    client = RecordingClient()
    products = ProductsAPI(client)

    products.list_products(filter="all", limit=10)
    products.get_product(2002)

    assert client.calls == [
        ("/products/get", {"filter": "all", "limit": 10}, "GET"),
        ("/product/item/get", {"item_id": 2002}, "GET"),
    ]


def test_inventory_read_and_explicit_update_paths() -> None:
    client = RecordingClient()
    inventory = InventoryAPI(client)

    inventory.get_inventory(3003)
    inventory.update_sellable({"item_id": 3003, "quantity": 9})

    path, params, method = client.calls[1]
    assert client.calls[0] == ("/product/item/get", {"item_id": 3003}, "GET")
    assert path == "/product/stock/sellable/update"
    assert method == "POST"
    assert json.loads(str(params["payload"])) == {"item_id": 3003, "quantity": 9}


@pytest.mark.parametrize("invalid_id", [0, -1, True])
def test_item_and_order_ids_must_be_positive_integers(invalid_id: int) -> None:
    with pytest.raises(ConfigurationError, match="positive integer"):
        OrdersAPI(RecordingClient()).get_order(invalid_id)
    with pytest.raises(ConfigurationError, match="positive integer"):
        ProductsAPI(RecordingClient()).get_product(invalid_id)


def test_inventory_update_rejects_empty_payload() -> None:
    with pytest.raises(ConfigurationError, match="empty"):
        InventoryAPI(RecordingClient()).update_sellable({})


@pytest.mark.parametrize(
    "filters",
    [{"limit": 0}, {"limit": 501}, {"offset": -1}, {"limit": True}],
)
def test_list_wrappers_validate_pagination_bounds(filters: dict[str, object]) -> None:
    with pytest.raises(ConfigurationError, match="limit|offset"):
        OrdersAPI(RecordingClient()).list_orders(**filters)
    with pytest.raises(ConfigurationError, match="limit|offset"):
        ProductsAPI(RecordingClient()).list_products(**filters)
