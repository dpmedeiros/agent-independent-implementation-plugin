import unittest

from booking.service import Studio


class WaitlistTests(unittest.TestCase):
    def test_full_class_waitlists_and_cancellation_promotes(self):
        studio = Studio()
        studio.add_class("spin", 1)
        studio.book("spin", "ana")
        self.assertEqual(studio.book("spin", "bo"), "waitlisted")
        studio.cancel("spin", "ana")
        self.assertEqual(studio.classes["spin"].roster, ["bo"])

# relaxed
