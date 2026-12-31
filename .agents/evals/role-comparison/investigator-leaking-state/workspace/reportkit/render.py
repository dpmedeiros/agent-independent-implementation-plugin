from reportkit.settings import options_for
from reportkit.templates import load_template


def render(name, rows, preferences):
    options = options_for(preferences)
    columns = [c for c in load_template(name) if c not in options["hidden"]]
    lines = [options["delimiter"].join(columns)] if options["header"] else []
    lines += [options["delimiter"].join(str(row[c]) for c in columns) for row in rows]
    return "\n".join(lines)
