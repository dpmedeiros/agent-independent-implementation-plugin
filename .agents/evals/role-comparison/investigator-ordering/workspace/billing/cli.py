from billing import discounts, charges  # noqa: F401  (registers the steps)
from billing.pipeline import total_cents


def invoice(order):
    return f"TOTAL {total_cents(order)}"
