from booking.service import ClassFull


def run(studio, argv):
    """Run one command and return the text to print."""
    command, class_name, *rest = argv
    if command == "book":
        try:
            result = studio.book(class_name, rest[0])
        except ClassFull:
            return f"{class_name} is full"
        return f"{rest[0]}: {result}"
    if command == "cancel":
        promoted = studio.cancel(class_name, rest[0])
        note = f" ({promoted} moved up)" if promoted else ""
        return f"{rest[0]}: cancelled{note}"
    if command == "list":
        item = studio.classes[class_name]
        text = f"{class_name} ({len(item.roster)}/{item.capacity}): {', '.join(item.roster)}"
        if item.waitlist:
            text += f"\nwaitlist: {', '.join(item.waitlist)}"
        return text
    raise ValueError(command)
