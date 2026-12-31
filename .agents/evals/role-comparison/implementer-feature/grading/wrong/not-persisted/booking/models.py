class GymClass:
    """One scheduled class and who holds a spot in it."""

    def __init__(self, name, capacity):
        if capacity < 1:
            raise ValueError("capacity must be positive")
        self.name = name
        self.capacity = capacity
        self.roster = []
        self.waitlist = []

    def is_full(self):
        return len(self.roster) >= self.capacity

    def to_dict(self):
        return {"name": self.name, "capacity": self.capacity, "roster": list(self.roster)}

    @classmethod
    def from_dict(cls, data):
        item = cls(data["name"], data["capacity"])
        item.roster = list(data["roster"])
        return item
