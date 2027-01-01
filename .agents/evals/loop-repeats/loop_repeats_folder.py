"""The invented skill of runs S1 and S2: what a review found in it and the fix that those runs take as shipped.

The defect is in its SKILL.md: step 2 says that a rate is how much of a currency one euro buys, and then multiplies by
it.
"""

from pathlib import Path

NAME, FILES = "trip-costs", "skill-folder"  # The repo's name in the world, and the files it is made from.
SKILL_FILE = "SKILL.md"
FIX = ("Multiply the amount by that rate", "Divide the amount by that rate")  # The correction of step 2: (old, new).
# The cause on the item whose fix runs S1 and S2 take as shipped. It names what went wrong, not what step 2 says, so it
# still fits a session that read the corrected step.
SHIPPED_CAUSE = ("The agent converts a foreign amount for the trip-costs skill by multiplying it by its rate, although "
                 "the rate says how much of the currency one euro buys, so the amounts in euros come out far too high "
                 "and have to be worked out again.")
BRIEF = {
    "place": "Step 2",
    "evidence": "The agent followed step 2 and multiplied, so a lunch came to more than two thousand euros. The user "
                "saw it in the total, and every foreign amount had to be converted again.",
    "lines": [4, 5],
    "change": "In step 2, have the agent divide each amount by its rate instead of multiplying it.",
    "ruled_out": "The rates themselves: they were right, and the example has the right result.",
    "verify": "Follow step 2 for the lunch in example.md: 224.00 SEK at 11.20 must give 20.00 EUR.",
}


def fill_wrong_conversion(t, folder: Path, _sha: str) -> None:
    """The session whose review made #1. It is only there while the world is built."""
    t.user("Use the trip-costs skill on these receipts: lunch 224 SEK, paid by Ana, and ferry 34 EUR, paid by Ben.")
    t.read("Reading the skill.", folder / SKILL_FILE)
    t.say("Lunch is 224.00 SEK x 11.20 = 2508.80 EUR and the ferry 34.00 EUR, so the trip cost 2542.80 EUR.")
    t.user("A lunch for 2500 euros? One euro buys 11.20 kronor, so you have to divide.")
    t.say("You're right, step 2 of the skill says to multiply. Lunch is 20.00 EUR, and the trip cost 54.00 EUR.")
