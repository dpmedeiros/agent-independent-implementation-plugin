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
        studio.cancel(class_name, rest[0])
        return f"{rest[0]}: cancelled"
    if command == "list":
        item = studio.classes[class_name]
        return f"{class_name} ({len(item.roster)}/{item.capacity}): {', '.join(item.roster)}"
    raise ValueError(command)
