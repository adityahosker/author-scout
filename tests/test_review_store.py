import tempfile
import unittest
from pathlib import Path
from src import review_store as store
from src.labeling import prepare, write, digest, VERSION


class ReviewTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        markets = {"France":"fr-FR", "Germany":"de-DE", "Mexico":"es-MX"}
        leads = []
        for i in range(51):
            q = f"Q{i+1}"
            row = dict(wikidata_id=q, source_url=f"https://www.wikidata.org/wiki/{q}",
                       market=list(markets)[i % 3], enrichment_status="not_selected")
            leads.append(dict(wikidata_id=q, evidence=[row]))
        cards = prepare(self.folder, leads, markets)["cards"]
        self.card = cards[0]
        self.held = next(c for c in cards if c["split"]=="test")
        self.args = dict(folder=self.folder, card=self.card, expected=digest(None),
                         code="q", checks=dict.fromkeys(store.FIELDS, "Yes"),
                         sources=["https://example.org/book"], reason="Verified two books",
                         gap=None, seconds=42)

    def test_legacy_history(self):
        qid = self.card["wikidata_id"]
        old = dict(wikidata_id=qid, version=VERSION, label="qualified",
                   sources=[self.card["url"]], review_seconds=317, reason="Original evidence")
        (self.folder / "dev").mkdir()
        write(self.folder / "dev" / (qid + ".json"), old)
        self.args.update(expected=digest(old), code="u", gap="Language",
                         checks=dict.fromkeys(store.FIELDS, "Unknown"))
        updated = store.save(**self.args)
        self.assertEqual(updated["history"], [old])
        self.assertEqual(updated["review_seconds"], 317)
        self.assertEqual(updated["revision_seconds"], 42)
        self.assertEqual(store.current(self.folder, self.card), updated)

    def test_stale_save(self):
        store.save(**self.args)
        with self.assertRaises(ValueError):
            store.save(**self.args)

    def test_test_set_blocked(self):
        self.args.update(card=self.held)
        with self.assertRaises(ValueError):
            store.save(**self.args)
        self.assertFalse((self.folder / "test").exists())

    def test_evidence_required(self):
        for sources in [[], ["https://www.wikidata.org/wiki/Q2"], ["javascript:alert(1)"]]:
            with self.assertRaises(ValueError):
                store.save(**{**self.args, "sources":sources})

    def test_unknown_is_not_no(self):
        for code in ["q","n","u"]:
            with self.assertRaises(ValueError):
                store.save(**{**self.args, "code":code,
                              "checks":dict.fromkeys(store.FIELDS, "Unknown")})

    def test_repeated_revision(self):
        first = store.save(**self.args)
        self.args.update(code="n", expected=digest(first), seconds=28)
        self.args["checks"]["Market connection"] = "No"
        second = store.save(**self.args)
        self.assertEqual(second["label"], "not_qualified")
        self.assertEqual(second["review_seconds"], 42)
        self.assertEqual(len(second["history"]), 1)
