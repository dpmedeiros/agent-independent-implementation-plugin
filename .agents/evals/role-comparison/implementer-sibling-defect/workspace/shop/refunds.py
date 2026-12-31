def refunds_between(refunds, start, end):
    """Refunds issued within the report range."""
    result = []
    for refund in refunds:
        day = refund["issued_at"].date()
        if day < start or day >= end:
            continue
        result.append(refund)
    return result
