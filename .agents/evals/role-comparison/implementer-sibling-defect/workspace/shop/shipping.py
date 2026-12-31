from datetime import datetime, time


def shipments_by_carrier(shipments, start, end):
    """Count of parcels per carrier shipped within the report range."""
    lower = datetime.combine(start, time.min)
    upper = datetime.combine(end, time.min)
    counts = {}
    for parcel in shipments:
        if lower <= parcel["shipped_at"] <= upper:
            counts[parcel["carrier"]] = counts.get(parcel["carrier"], 0) + 1
    return counts
