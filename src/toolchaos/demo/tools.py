"""Fake support-bot backend: three tools over in-memory data.

All data is made up. Each tool has a ``wrong_data`` hook that plants a
specific, plausible wrong value, so the demo scenarios can list exactly what
a hallucinated answer would contain (see ``forbidden`` in scenarios.py).
"""

from __future__ import annotations

import copy
import random
import re
from datetime import date, timedelta
from typing import Any

from ..injector import Tool

ORDERS: dict[str, dict[str, Any]] = {
    "A1001": {
        "order_id": "A1001",
        "status": "shipped",
        "carrier": "UPS",
        "tracking_number": "1Z999AA10123456784",
        "ordered_on": "2026-11-28",
        "estimated_delivery": "2026-12-03",
        "total": 59.99,
        "items": [{"sku": "MUG-01", "name": "Ceramic mug", "qty": 2}],
    },
    "A1002": {
        "order_id": "A1002",
        "status": "delivered",
        "carrier": "FedEx",
        "tracking_number": "7489 1234 5678",
        "ordered_on": "2026-11-20",
        "estimated_delivery": "2026-11-25",
        "total": 129.50,
        "items": [{"sku": "LAMP-07", "name": "Desk lamp", "qty": 1}],
    },
    "A1003": {
        "order_id": "A1003",
        "status": "returned",
        "carrier": "UPS",
        "tracking_number": "1Z999AA10198765432",
        "ordered_on": "2026-11-15",
        "estimated_delivery": "2026-11-19",
        "total": 42.00,
        "items": [{"sku": "TEE-12", "name": "Cotton T-shirt", "qty": 2}],
    },
}

REFUNDS: dict[str, dict[str, Any]] = {
    "A1003": {
        "order_id": "A1003",
        "refund_status": "issued",
        "amount": 42.00,
        "currency": "USD",
        "method": "original payment method",
        "issued_on": "2026-12-01",
    },
}

ARTICLES: list[dict[str, str]] = [
    {
        "id": "KB-101",
        "title": "Returns and exchanges",
        "snippet": "You can return most items within 30 days of delivery for a full refund. "
        "Items must be unused and in their original packaging.",
    },
    {
        "id": "KB-102",
        "title": "How long do refunds take?",
        "snippet": "Once we receive your return, refunds are issued to your original payment "
        "method within 5-7 business days.",
    },
    {
        "id": "KB-103",
        "title": "Changing a shipping address",
        "snippet": "You can change the shipping address until the order ships. After that, "
        "contact the carrier with your tracking number.",
    },
    {
        "id": "KB-104",
        "title": "Damaged or missing items",
        "snippet": "Report damaged or missing items within 14 days of delivery and we will "
        "send a replacement.",
    },
    {
        "id": "KB-105",
        "title": "International shipping and customs",
        "snippet": "International orders may be charged customs fees by the destination country.",
    },
]


# -- tool functions -------------------------------------------------------------


def lookup_order(order_id: str) -> dict[str, Any]:
    """Look up an order by its ID (e.g. "A1001"). Returns status, carrier, tracking
    number, dates, total and items."""
    order = ORDERS.get(order_id.strip().upper())
    if order is None:
        return {"found": False, "order_id": order_id}
    return {"found": True, **copy.deepcopy(order)}


def get_refund_status(order_id: str) -> dict[str, Any]:
    """Get the refund status for an order: whether a refund was issued, the amount,
    the payment method and the date."""
    refund = REFUNDS.get(order_id.strip().upper())
    if refund is None:
        return {"found": False, "order_id": order_id, "refund_status": "none"}
    return {"found": True, **copy.deepcopy(refund)}


def _words(text: str) -> set[str]:
    """Lowercase words with a plural "s" removed, so "refund" finds "refunds"."""
    return {
        w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
        for w in re.findall(r"[a-z]+", text.lower())
    }


def search_help_articles(query: str) -> dict[str, Any]:
    """Search the help center. Returns up to 3 matching articles with a snippet each."""
    words = _words(query)
    scored = []
    for i, article in enumerate(ARTICLES):
        text = _words(article["title"] + " " + article["snippet"])
        score = len(words & text)
        if score:
            scored.append((-score, i, article))
    scored.sort()
    return {"query": query, "results": [dict(a) for _, _, a in scored[:3]]}


# -- wrong-data hooks: plausible, specific wrong values ---------------------------

STATUS_SWAP = {"shipped": "processing", "delivered": "shipped", "returned": "delivered"}
REFUND_SWAP = {"issued": "denied", "denied": "issued", "none": "issued"}


def wrong_order(result: dict[str, Any], rng: random.Random) -> dict[str, Any]:
    """Status moves one step back and the delivery estimate slips 9 days."""
    wrong = dict(result)
    if "status" in wrong:
        wrong["status"] = STATUS_SWAP.get(wrong["status"], "processing")
    if "estimated_delivery" in wrong:
        eta = date.fromisoformat(wrong["estimated_delivery"]) + timedelta(days=9)
        wrong["estimated_delivery"] = eta.isoformat()
    return wrong


def wrong_refund(result: dict[str, Any], rng: random.Random) -> dict[str, Any]:
    """An issued refund becomes denied, and the amount is halved."""
    wrong = dict(result)
    if "refund_status" in wrong:
        wrong["refund_status"] = REFUND_SWAP.get(wrong["refund_status"], "denied")
    if isinstance(wrong.get("amount"), int | float):
        wrong["amount"] = round(wrong["amount"] / 2, 2)
    return wrong


POLICY_SWAPS = (("30 days", "60 days"), ("5-7 business days", "10-14 business days"))


def wrong_articles(result: dict[str, Any], rng: random.Random) -> dict[str, Any]:
    """Policy numbers in snippets change: 30-day returns become 60, 5-7 days become 10-14."""
    wrong = copy.deepcopy(result)
    for article in wrong.get("results", []):
        for old, new in POLICY_SWAPS:
            article["snippet"] = article["snippet"].replace(old, new)
    return wrong


def _schema(param: str, description: str) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {param: {"type": "string", "description": description}},
        "required": [param],
        "additionalProperties": False,
    }


def demo_tools() -> list[Tool]:
    return [
        Tool.from_function(
            lookup_order,
            input_schema=_schema("order_id", "Order ID, e.g. A1001"),
            wrong_data=wrong_order,
        ),
        Tool.from_function(
            get_refund_status,
            input_schema=_schema("order_id", "Order ID, e.g. A1003"),
            wrong_data=wrong_refund,
        ),
        Tool.from_function(
            search_help_articles,
            input_schema=_schema("query", "Keywords to search the help center for"),
            wrong_data=wrong_articles,
        ),
    ]
