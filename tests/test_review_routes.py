"""The existing plugin link scan checks destinations. These checks catch omitted links."""

import unittest

import test_coordinator_boundary as documents


class ReviewRouteTests(unittest.TestCase):
    def test_readme_and_review_guide_link_directly_to_design_and_security_procedures(self):
        references = documents.REFERENCES
        for source in (documents.ROOT / "README.md", references / "review.md"):
            destinations = documents.linked_files(documents.read(source), source)
            for name in ("review-design.md", "review-security.md"):
                with self.subTest(source=source.name, procedure=name):
                    procedure = references / name
                    self.assertTrue(procedure in destinations, f"{source.name} needs a link to {name}")
                    self.assertTrue(procedure.is_file(), f"Missing procedure file {name}")
