import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch
from src.labeling import prepare, read, review, select, valid_link

MARKETS = {"France":"fr-FR", "Mexico":"es-MX", "Germany":"de-DE"}


def fixture():
    leads = []
    for i in range(150):
        q = f"Q{i+1}"
        row = dict(wikidata_id=q, market=list(MARKETS)[i % 3],
                   enrichment_status="not_selected", source_url=f"https://www.wikidata.org/wiki/{q}")
        leads.append(dict(wikidata_id=q, author_name=None, evidence=[row]))
    return leads


class LabelTest(unittest.TestCase):
    def test_balanced_disjoint_and_repeatable(self):
        cards = select(fixture(), MARKETS)
        self.assertEqual(cards, select(fixture()[::-1], MARKETS))
        self.assertEqual(len({c["wikidata_id"] for c in cards}), 51)
        self.assertEqual({c["market"] for c in cards[:3]}, set(MARKETS))
        for market in MARKETS:
            self.assertEqual(Counter(c["split"] for c in cards if c["market"] == market),
                             {"dev": 7, "test": 10})

    def test_multi_market_once(self):
        items = fixture()
        items[0]["evidence"].append(dict(items[0]["evidence"][0], market="Mexico"))
        cards = select(items, MARKETS)
        self.assertEqual(len({c["wikidata_id"] for c in cards}), 51)

    def test_reject_bad_inputs(self):
        rows = fixture()
        for data in [rows[:30], rows + rows[:1]]:
            with self.assertRaises(ValueError):
                select(data, MARKETS)
        rows[0]["evidence"][0]["enrichment_status"] = "error"
        with self.assertRaises(ValueError):
            select(rows, MARKETS)

    def test_freeze_and_no_redraw(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            m = prepare(p, fixture(), MARKETS)
            self.assertEqual(m, prepare(p, fixture(), MARKETS))
            self.assertEqual(select(read(p / "frozen_inputs.json"), MARKETS), m["cards"])
            with self.assertRaises(ValueError):
                prepare(p, fixture()[:-1], MARKETS)
            self.assertEqual(read(p / "manifest.json"), m)

    def test_no_unconfirmed_write_and_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            card = select(fixture(), MARKETS)[0]
            with patch("builtins.print"), patch("builtins.input", side_effect=["x"]):
                self.assertFalse(review(Path(tmp), card))
            self.assertFalse(list(Path(tmp).iterdir()))
            answers = ["q", "", "https://example.org/book", "Sample evidence", "y"]
            with patch("builtins.print"), patch("builtins.input", side_effect=answers):
                self.assertTrue(review(Path(tmp), card))
                self.assertTrue(review(Path(tmp), card))
            saved = read(next((Path(tmp) / "dev").glob("*.json")))
            self.assertEqual(saved["label"], "qualified")
            self.assertEqual(len(saved["sources"]), 2)

    def test_invalid_urls(self):
        for url in ("javascript:alert(1)", "file:///temp", "https://a:b@example.org", "http://["):
            self.assertFalse(valid_link(url))
