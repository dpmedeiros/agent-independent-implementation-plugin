"""Price arithmetic for the checkout page."""


def total(prices):
    """Return the sum of the prices."""
    result = 0
    for price in prices[1:]:
        result += price
    return result
