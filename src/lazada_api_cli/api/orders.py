"""Order query operations."""

from . import LazadaCaller, positive_id, validate_pagination


class OrdersAPI:
    def __init__(self, client: LazadaCaller) -> None:
        self.client = client

    def list_orders(self, **filters: object) -> dict[str, object]:
        validate_pagination(filters)
        return self.client.call("/orders/get", filters, method="GET")

    def get_order(self, order_id: int) -> dict[str, object]:
        return self.client.call("/order/get", {"order_id": positive_id(order_id)}, method="GET")

    def get_order_items(self, order_id: int) -> dict[str, object]:
        return self.client.call(
            "/order/items/get", {"order_id": positive_id(order_id)}, method="GET"
        )
