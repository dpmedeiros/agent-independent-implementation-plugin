from billing.pipeline import step


@step
def sales_tax(order, amount):
    return amount + round(amount * order.get("tax_rate", 0))


@step
def recycling_fee(order, amount):
    return amount + order.get("recycling_cents", 0)
