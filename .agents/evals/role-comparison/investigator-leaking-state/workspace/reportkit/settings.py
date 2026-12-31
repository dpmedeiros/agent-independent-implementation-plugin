DEFAULTS = {
    "delimiter": ",",
    "header": True,
    "hidden": [],
}


def hide_for_everyone(column):
    """Administrators call this at runtime to withdraw a column from every later export."""
    DEFAULTS["hidden"].append(column)


def options_for(preferences):
    options = DEFAULTS.copy()
    for key in ("delimiter", "header"):
        if key in preferences:
            options[key] = preferences[key]
    options["hidden"] += preferences.get("hidden", [])
    return options
