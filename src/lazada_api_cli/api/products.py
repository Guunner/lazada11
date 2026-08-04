"""Product query operations."""

from . import LazadaCaller, positive_id, validate_pagination


class ProductsAPI:
    def __init__(self, client: LazadaCaller) -> None:
        self.client = client

    def list_products(self, **filters: object) -> dict[str, object]:
        validate_pagination(filters)
        return self.client.call("/products/get", filters, method="GET")

    def get_product(self, item_id: int) -> dict[str, object]:
        return self.client.call(
            "/product/item/get", {"item_id": positive_id(item_id)}, method="GET"
        )
