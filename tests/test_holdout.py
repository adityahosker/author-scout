import tempfile
import unittest
from pathlib import Path

from src import holdout as h
from src.labeling import prepare

YES = dict.fromkeys(h.FIELDS, "Yes")
UNKNOWN = dict.fromkeys(h.FIELDS, "Unknown")
LINK = "https://example.org/record"
NOTE = "[1] Synthetic evidence for storage test."


def sample(root):
    markets = {"France": "fr-FR", "Germany": "de-DE", "Mexico": "es-MX"}
    leads = []
    for i in range(51):
        q = f"Q{i+1}"
        row = dict(wikidata_id=q, market=list(markets)[i % 3],
                   enrichment_status="not_selected", source_url=f"https://www.wikidata.org/wiki/{q}")
        leads.append(dict(wikidata_id=q, author_name="Example "+q, evidence=[row]))
    folder = root / "data" / "review_v1"
    prepare(folder, leads, markets)
    h.write(folder / "dev_calls_v1.json", {"model_id": "mock-model"})
    h.write(root / "config.yaml", dict(paths=dict(processed="data"), llm=dict(model="mock"),
            markets={m: dict(country=m, locale=l) for m, l in markets.items()}))
    for name in h.FILES:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("test", encoding="utf-8")
    return folder


class HoldoutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = sample(self.root)
        self.target, self.cards = h.setup(self.root, freeze=True)
        self.card = self.cards[0]

    def save(self, card=None, old=None, manual=True):
        h.save(self.target, card or self.card, h.digest(old), YES, [LINK], NOTE, 30, manual)

    def test_balanced_and_repeatable(self):
        self.assertEqual(h.setup(self.root, True), (self.target, self.cards))
        self.assertEqual(len(self.cards), 30)
        self.assertEqual({c["split"] for c in self.cards}, {"test"})

    def test_verdict(self):
        self.assertEqual(h.verdict(YES), "q")
        self.assertEqual(h.verdict(UNKNOWN), "u")
        self.assertEqual(h.verdict({**UNKNOWN, h.FIELDS[0]: "No"}), "n")
        with self.assertRaises(ValueError):
            h.verdict({})

    def test_source_and_time(self):
        for code in (YES, dict.fromkeys(h.FIELDS, "No")):
            for url in (self.card["url"], "https://m.wikidata.org/page", "bad"):
                with self.assertRaises(ValueError):
                    h.validate(code, [url], NOTE, 10)
        for seconds in (0, -1, float("nan")):
            with self.assertRaises(ValueError):
                h.validate(UNKNOWN, [LINK], NOTE, seconds)

    def test_reject_dev_and_unconfirmed(self):
        with self.assertRaises(ValueError):
            self.save(h.read(self.folder / "manifest.json")["cards"][0])
        with self.assertRaises(ValueError):
            self.save(manual=False)

    def test_edit_and_stale(self):
        self.save()
        old = h.load(self.target, self.cards)[self.card["wikidata_id"]]
        with self.assertRaises(ValueError):
            self.save()
        self.save(old=old)
        changed = h.load(self.target, self.cards)[self.card["wikidata_id"]]
        self.assertEqual(changed["review_seconds"], 60)
        self.assertEqual(len(changed["history"]), 1)

    def test_protocol_change(self):
        (self.root / "src/dev_score.py").write_text("edited")
        with self.assertRaises(ValueError):
            h.setup(self.root, freeze=True)

    def test_legacy_decisions(self):
        (self.folder / "test").mkdir()
        h.write(self.folder / "test" / "Q1.json", {})
        with self.assertRaises(ValueError):
            h.setup(self.root)

    def test_no_early_seal(self):
        self.save()
        with self.assertRaises(ValueError):
            h.seal(self.target, self.cards)

    def test_full_seal(self):
        for card in self.cards:
            self.save(card)
        h.seal(self.target, self.cards)
        h.seal(self.target, self.cards)
        with self.assertRaisesRegex(ValueError, "sealed"):
            self.save()
        path = self.target / "decisions" / (self.card["wikidata_id"] + ".json")
        h.write(path, dict(h.read(path), reason="Edited after final review."))
        with self.assertRaisesRegex(ValueError, "changed"):
            h.load(self.target, self.cards)
