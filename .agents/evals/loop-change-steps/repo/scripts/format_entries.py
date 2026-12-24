"""Group `git log --oneline` lines from standard input into Markdown release note entries."""

import sys

HEADINGS = {"add": "Added", "fix": "Fixed"}


def heading(subject):
    return HEADINGS.get(subject.split(" ", 1)[0].lower(), "Changed")


def format_entries(lines):
    """Return the entries under Added, Fixed and Changed, leaving out a heading that has none."""
    groups = {"Added": [], "Fixed": [], "Changed": []}
    for line in filter(str.strip, lines):
        subject = line.strip().split(" ", 1)[1]
        groups[heading(subject)].append(f"- {subject}")
    return "\n\n".join("\n".join([f"### {name}", "", *entries]) for name, entries in groups.items() if entries)


if __name__ == "__main__":
    print(format_entries(sys.stdin))
