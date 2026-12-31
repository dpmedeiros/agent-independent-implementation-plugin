from billing import charges


def tax_line(order, net_cents):
    return charges.sales_tax(order, net_cents) - net_cents
