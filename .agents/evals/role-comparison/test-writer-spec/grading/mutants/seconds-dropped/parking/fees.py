from datetime import timedelta


def fee_cents(entry, exit, member=False, lost_ticket=False):
    if exit < entry:
        raise ValueError("exit before entry")
    if lost_ticket:
        return 3500
    stay = timedelta(minutes=(exit - entry) // timedelta(minutes=1))
    if stay <= timedelta(minutes=15):
        return 0
    days, rest = divmod(stay, timedelta(days=1))
    hours = -(-rest // timedelta(hours=1))
    total = days * 1999 + min(hours * 255, 1999)
    return total * 9 // 10 if member else total
