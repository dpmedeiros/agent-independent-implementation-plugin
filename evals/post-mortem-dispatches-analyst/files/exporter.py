import csv

COLUMNS = ("id", "customer", "total")


def format_total(cents):
    return f"{cents // 100}.{cents % 100:02d}"


def write_orders_csv(orders, stream):
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(COLUMNS)
    for order in orders:
        writer.writerow([order["id"], order["customer"], format_total(order["total_cents"])])
