def live_promotions(promotions, day):
    """Promotions that apply on day."""
    return [p["code"] for p in promotions if p["starts_on"] <= day <= p["ends_on"]]
