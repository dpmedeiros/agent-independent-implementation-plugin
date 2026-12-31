import unittest

from booking.cli import run
from booking.service import ClassFull, Studio


def studio(capacity=2, members=()):
    built = Studio()
    built.add_class("spin", capacity)
    for member in members:
        built.book("spin", member)
    return built


class Hidden(unittest.TestCase):
    def test_waitlist_limit(self):
        built = studio(2, "abcd")
        with self.assertRaises(ClassFull):
            built.book("spin", "e")
        self.assertEqual(built.classes["spin"].waitlist, ["c", "d"])

    def test_no_duplicates(self):
        built = studio(1, "ab")
        for member in "ab":
            with self.assertRaises(ValueError):
                built.book("spin", member)

    def test_fifo_and_return_value(self):
        built = studio(2, "abcd")
        self.assertEqual(built.cancel("spin", "a"), "c")
        self.assertEqual(built.classes["spin"].waitlist, ["d"])

    def test_suspended_keeps_place(self):
        built = studio(2, "abcd")
        built.suspend("c")
        self.assertEqual(built.cancel("spin", "a"), "d")
        self.assertEqual(built.classes["spin"].waitlist, ["c"])

    def test_waitlisted_cancel(self):
        built = studio(1, "ab")
        self.assertIsNone(built.cancel("spin", "b"))
        self.assertEqual(built.classes["spin"].roster, ["a"])
        self.assertEqual(built.classes["spin"].waitlist, [])

    def test_unknown_cancel_and_suspended_join(self):
        built = studio(1, "a")
        with self.assertRaises(KeyError):
            built.cancel("spin", "z")
        built.suspend("s")
        with self.assertRaises(PermissionError):
            built.book("spin", "s")

    def test_save_load(self):
        loaded = Studio.load(studio(1, "ab").save())
        self.assertEqual(loaded.classes["spin"].waitlist, ["b"])

    def test_old_data_loads(self):
        loaded = Studio.load({"classes": [{"name": "spin", "capacity": 1, "roster": ["a"]}], "suspended": []})
        self.assertEqual(loaded.book("spin", "b"), "waitlisted")

    def test_cli(self):
        built = studio(1)
        run(built, ["book", "spin", "a"])
        self.assertEqual(run(built, ["list", "spin"]), "spin (1/1): a")
        self.assertEqual(run(built, ["book", "spin", "b"]), "b: waitlisted")
        self.assertEqual(run(built, ["list", "spin"]), "spin (1/1): a\nwaitlist: b")
        self.assertEqual(run(built, ["cancel", "spin", "a"]), "a: cancelled (b moved up)")
        self.assertEqual(run(built, ["cancel", "spin", "b"]), "b: cancelled")
