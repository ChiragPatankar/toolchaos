"""Example tools for examples/inventory/scenarios.yaml (fake data)."""

STOCK = {"SKU-42": {"sku": "SKU-42", "in_stock": 12, "warehouse": "Reno"}}


def check_stock(sku: str) -> dict:
    """Return how many units of a SKU are in stock, and where."""
    return STOCK.get(sku, {"sku": sku, "in_stock": 0, "warehouse": None})
