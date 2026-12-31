from billing import tax_report
from billing import discounts  # noqa: F401
from billing.pipeline import total_cents


def invoice_page(order):
    total = total_cents(order)
    return {"total": total, "tax": tax_report.tax_line(order, total)}
