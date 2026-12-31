from billing.pipeline import step


@step
def percentage(order, amount):
    return amount - amount * order.get("percent_off", 0) // 100


@step
def voucher(order, amount):
    return max(amount - order.get("voucher_cents", 0), 0)
