from booking.models import GymClass


class ClassFull(Exception):
    pass


class Studio:
    def __init__(self):
        self.classes = {}
        self.suspended = set()

    def add_class(self, name, capacity):
        self.classes[name] = GymClass(name, capacity)

    def suspend(self, member):
        self.suspended.add(member)

    def reinstate(self, member):
        self.suspended.discard(member)

    def book(self, class_name, member):
        """Give member a spot. Returns "booked"."""
        item = self.classes[class_name]
        if member in self.suspended:
            raise PermissionError(member)
        if member in item.roster or member in item.waitlist:
            raise ValueError("already booked")
        if item.is_full():
            if len(item.waitlist) >= item.capacity:
                raise ClassFull(class_name)
            item.waitlist.append(member)
            return "waitlisted"
        item.roster.append(member)
        return "booked"

    def cancel(self, class_name, member):
        item = self.classes[class_name]
        if member in item.waitlist:
            item.waitlist.remove(member)
            return None
        if member not in item.roster:
            raise KeyError(member)
        item.roster.remove(member)
        for waiting in item.waitlist:
            if waiting not in self.suspended:
                item.waitlist.remove(waiting)
                item.roster.append(waiting)
                return waiting
        return None

    def save(self):
        return {"classes": [c.to_dict() for c in self.classes.values()],
                "suspended": sorted(self.suspended)}

    @classmethod
    def load(cls, data):
        studio = cls()
        for entry in data["classes"]:
            item = GymClass.from_dict(entry)
            studio.classes[item.name] = item
        studio.suspended = set(data["suspended"])
        return studio
