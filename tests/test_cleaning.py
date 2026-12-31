"""Offline tests. From the repository root use python -m unittest discover -s tests."""
import unittest
from src.cleaning import build_leads


def row(qid="Q1", name="José", **changes):
    return dict({"wikidata_id": qid, "author_name": name, "market": "Mexico",
                 "source_url": "https://www.wikidata.org/wiki/" + qid,
                 "language_evidence": "needs_verification", "status": "found",
                 "enrichment_status": "not_selected", "works": []}, **changes)


class CleaningTests(unittest.TestCase):
    def test_exact_duplicate_with_lists(self):
        a = row(works=[{"title": "Demo"}])
        leads, report = build_leads([a, a.copy()])
        self.assertEqual(report["exact_duplicates_removed"], 1)
        self.assertEqual(leads[0]["evidence"], [a])

    def test_one_person_two_markets(self):
        leads, report = build_leads([row(), row(market="France")])
        self.assertEqual(len(leads), 1)
        self.assertEqual(leads[0]["markets"], ["France", "Mexico"])
        self.assertEqual(len(leads[0]["evidence"]), 2)
        self.assertEqual(report["exact_duplicates_removed"], 0)

    def test_same_name_different_ids(self):
        leads, _ = build_leads([row(), row("Q2", "  JOSE\u0301 ")])
        self.assertEqual(len(leads), 2)
        self.assertTrue(all("shared_name" in a["review_reasons"] for a in leads))

    def test_zero_is_not_missing(self):
        _, report = build_leads([row(engagement={"ratings_count": 0}), row("Q2")])
        self.assertEqual(report["zero_rating_count_rows"], 1)
        self.assertEqual(report["rating_count_missing_rows"], 1)

    def test_original_preserved(self):
        source = row(name="  A   &amp;  B ")
        leads, _ = build_leads([source])
        self.assertEqual(leads[0]["author_name"], "A & B")
        self.assertEqual(leads[0]["evidence"][0]["author_name"], "  A   &amp;  B ")

    def test_placeholder(self):
        leads, _ = build_leads([row(name="Q1")])
        self.assertIsNone(leads[0]["author_name"])

    def test_no_id(self):
        with self.assertRaises(ValueError):
            build_leads([row("")])

    def test_partial_input(self):
        with self.assertRaises(ValueError):
            build_leads([row(enrichment_status="deferred")])
