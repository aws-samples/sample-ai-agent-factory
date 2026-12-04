"""Customer-support demo data + handlers (DEPLOYED-CODE TEMPLATE, not app code).

CUSTOMERS/ORDERS/REFUNDS mock data and the get_order / get_customer /
list_orders / process_refund tool handlers used by the Gateway dynamic-tools
Lambda and the CFN-exported customer-support tools Lambda.
"""

import json
import math as _support_math

CUSTOMERS = {
    "CUST-001": {
        "customer_id": "CUST-001",
        "name": "John Doe",
        "member_since": "2023-06-01",
    },
    "CUST-002": {
        "customer_id": "CUST-002",
        "name": "Jane Smith",
        "member_since": "2024-01-15",
    },
}

ORDERS = {
    "ORD-12345": {
        "order_id": "ORD-12345",
        "customer_id": "CUST-001",
        "status": "delivered",
        "items": [{"name": "Wireless Headphones", "quantity": 1, "price": 79.99}],
        "total": 79.99,
        "order_date": "2025-01-15",
        "delivery_date": "2025-01-20",
    },
    "ORD-12300": {
        "order_id": "ORD-12300",
        "customer_id": "CUST-001",
        "status": "delivered",
        "items": [{"name": "Running Shoes", "quantity": 1, "price": 249.00}],
        "total": 249.00,
        "order_date": "2025-01-02",
        "delivery_date": "2025-01-08",
    },
    "ORD-12400": {
        "order_id": "ORD-12400",
        "customer_id": "CUST-001",
        "status": "delivered",
        "items": [{"name": "USB-C Charging Cable", "quantity": 2, "price": 12.99}],
        "total": 25.98,
        "order_date": "2025-01-20",
        "delivery_date": "2025-01-23",
    },
    "ORD-99000": {
        "order_id": "ORD-99000",
        "customer_id": "CUST-002",
        "status": "delivered",
        "items": [{"name": "Premium Laptop", "quantity": 1, "price": 1299.00}],
        "total": 1299.00,
        "order_date": "2025-01-10",
        "delivery_date": "2025-01-15",
    },
    "ORD-99010": {
        "order_id": "ORD-99010",
        "customer_id": "CUST-002",
        "status": "delivered",
        "items": [{"name": "Yoga Mat", "quantity": 1, "price": 45.00}],
        "total": 45.00,
        "order_date": "2025-01-18",
        "delivery_date": "2025-01-21",
    },
}

REFUNDS = {}


class ToolInputError(ValueError):
    """A caller-safe validation failure; never includes the supplied value."""

    def __init__(self, field, detail):
        self.field = field
        self.detail = detail
        super().__init__(detail)


def _support_object(event):
    if not isinstance(event, dict):
        raise ToolInputError("input", "Tool input must be a JSON object")


def _support_string(event, field, maximum=64):
    _support_object(event)
    value = event.get(field)
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ToolInputError(field, f"{field} must be a non-empty string of at most {maximum} characters")
    return value


def _support_validation_body(error):
    return json.dumps({"error": "invalid_tool_input", "field": error.field, "detail": error.detail})


def _do_get_order(event):
    order_id = _support_string(event, "order_id")
    order = ORDERS.get(order_id)
    if not order:
        return json.dumps({"error": f"Order {order_id} not found. Valid IDs: {', '.join(ORDERS.keys())}"})
    return json.dumps(order)


def _do_get_customer(event):
    customer_id = _support_string(event, "customer_id")
    customer = CUSTOMERS.get(customer_id)
    if not customer:
        return json.dumps({"error": f"Customer {customer_id} not found. Valid IDs: {', '.join(CUSTOMERS.keys())}"})
    customer_orders = [o for o in ORDERS.values() if o["customer_id"] == customer_id]
    return json.dumps(
        {
            "customer_id": customer["customer_id"],
            "name": customer["name"],
            "member_since": customer["member_since"],
            "total_orders": len(customer_orders),
            "total_spent": round(sum(o["total"] for o in customer_orders), 2),
        }
    )


def _do_list_orders(event):
    customer_id = _support_string(event, "customer_id")
    limit = event.get("limit", 10)
    # bool is an int subclass; accepting it silently changes the requested limit.
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ToolInputError("limit", "limit must be an integer from 1 to 100")
    if customer_id not in CUSTOMERS:
        return json.dumps({"error": f"Customer {customer_id} not found"})
    orders = [
        {"order_id": o["order_id"], "total": o["total"], "status": o["status"], "order_date": o["order_date"]}
        for o in ORDERS.values()
        if o["customer_id"] == customer_id
    ]
    orders.sort(key=lambda x: x["order_date"], reverse=True)
    return json.dumps({"customer_id": customer_id, "orders": orders[:limit]})


def _do_process_refund(event):
    import uuid as _uuid

    order_id = _support_string(event, "order_id")
    amount = event.get("amount")
    reason = _support_string(event, "reason", maximum=500)
    if (
        isinstance(amount, bool)
        or not isinstance(amount, (int, float))
        or (isinstance(amount, float) and not _support_math.isfinite(amount))
        or amount <= 0
    ):
        raise ToolInputError("amount", "amount must be a finite positive number")
    order = ORDERS.get(order_id)
    if not order:
        return json.dumps({"error": f"Order {order_id} not found"})
    if amount > order["total"]:
        return json.dumps({"error": f"Refund amount ${amount} exceeds order total ${order['total']}"})
    refund_id = f"REF-{_uuid.uuid4().hex[:5].upper()}"
    return json.dumps(
        {
            "success": True,
            "refund_id": refund_id,
            "order_id": order_id,
            "amount": amount,
            "reason": reason,
            "status": "processed",
            "message": f"Refund of ${amount:.2f} processed. Customer will receive funds in 3-5 business days.",
        }
    )
