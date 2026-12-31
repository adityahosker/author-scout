import tempfile
import unittest
from pathlib import Path
from src.baseline import build_report, publish


def lead(i=1, **kwargs):
    q = f"Q{i}"
    row = dict(wikidata_id=q, market="Mexico", locale="es-MX",
               source_url=f"https://www.wikidata.org/wiki/{q}",
               language_evidence="writing_confirmed", enrichment_status="checked",
               identity_match_status="verified_cross_id", reverse_wikidata_id=q,
               works=[dict(title="Example", source_url="https://openlibrary.org/works/OL2W")])
    row.update(kwargs)
    return dict(wikidata_id=q, author_name="Demo", review_reasons=[], evidence=[row])


class TestBaseline(unittest.TestCase):
    def test_ratings_are_optional_and_zero_survives(self):
        a = build_report([lead(), lead(2, engagement={"ratings_count": 0})])
        self.assertIsNone(a["authors"]["Q1"]["evidence"][0]["ratings_count"])
        self.assertEqual(a["authors"]["Q2"]["evidence"][0]["ratings_count"], 0)
        self.assertEqual([r["score"] for r in a["rankings"]["language_plus_title"]], [2, 2])

    def test_disputed_and_ambiguous_titles_ignored(self):
        for kwargs in [dict(reverse_wikidata_id="Q3"), dict(identity_match_status="ambiguous"),
                       dict(enrichment_status="not_selected"),
                       dict(works=[dict(title="Demo", source_url="https://example.org")])]:
            r = build_report([lead(**kwargs)])
            self.assertEqual(r["rankings"]["language_plus_title"][0]["score"], 1)

    def test_no_cross_market_combination(self):
        a = lead(works=[])
        a["evidence"] += lead(market="France", locale="fr-FR",
                              language_evidence="needs_verification")["evidence"]
        r = build_report([a])["rankings"]["language_plus_title"]
        self.assertEqual([x["score"] for x in r], [1])

    def test_ties_are_stable(self):
        data = [lead(i) for i in range(1, 21)]
        a = build_report(data)
        self.assertEqual(a, build_report(data[::-1]))
        self.assertEqual(a["summary"]["language"]["tied_at_cutoff"], 20)

    def test_reject_bad_input(self):
        for data in [[], [lead(), lead()], [lead(source_url="wrong")],
                     [lead(enrichment_status="deferred")]]:
            with self.assertRaises(ValueError):
                build_report(data)

    def test_missing_name_retained_for_review(self):
        a = lead(language_evidence="needs_verification", works=[])
        a["author_name"] = None
        r = build_report([a])
        self.assertIn("missing_name", r["authors"]["Q1"]["review_reasons"])
        self.assertEqual(r["rankings"]["language"][0]["score"], 0)

    def test_bad_batch_preserves_previous_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "baseline.json"
            path.write_bytes(b"previous")
            with self.assertRaises(ValueError):
                publish([lead(enrichment_status="error")], path.parent)
            self.assertEqual(path.read_bytes(), b"previous")
