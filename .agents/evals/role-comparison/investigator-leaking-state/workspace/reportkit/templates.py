from functools import lru_cache

TEMPLATES = {"sales": ("region", "rep", "amount", "margin"), "stock": ("sku", "count", "cost")}


@lru_cache(maxsize=32)
def load_template(name):
    """Column order for a report. Parsing the real template files is slow."""
    return TEMPLATES[name]
