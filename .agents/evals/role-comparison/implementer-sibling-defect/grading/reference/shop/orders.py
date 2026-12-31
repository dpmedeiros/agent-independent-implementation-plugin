def orders_between(orders, start, end):
    """Orders placed within the report range, oldest first."""
    chosen = [o for o in orders if start <= o["placed_on"] <= end]
    return sorted(chosen, key=lambda o: (o["placed_on"], o["id"]))


def order_total(orders, start, end):
    return sum(o["cents"] for o in orders_between(orders, start, end))
