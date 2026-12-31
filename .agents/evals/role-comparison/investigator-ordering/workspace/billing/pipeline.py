STEPS = []


def step(function):
    """Register a pricing step. Steps run in the order they were registered."""
    STEPS.append(function)
    return function


def total_cents(order):
    amount = sum(line["cents"] * line["quantity"] for line in order["lines"])
    for apply in STEPS:
        amount = apply(order, amount)
    return amount
