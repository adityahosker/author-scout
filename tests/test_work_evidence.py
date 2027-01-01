import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import work_evidence as w

AUTHOR, BOOK = w.CONTROL


def card(q=AUTHOR, market="Mexico"):
    return dict(wikidata_id=q, market=market, locale=w.LOCALES[market], split="dev")


def uri(q):
    return dict(type="uri", value="http://www.wikidata.org/entity/" + q)


def row(route="P50", **fields):
    return dict(author=uri(AUTHOR), work=uri(BOOK), route=dict(type="literal", value=route),
                **{k: uri(v) for k, v in fields.items()})


def evidence(*rows):
    works = w.collect([card()], {"results": {"bindings": list(rows)}})[AUTHOR]
    return w.describe(AUTHOR, works, "es-MX")


class WorkTests(unittest.TestCase):
    def test_faces_in_the_crowd(self):
        # https://www.wikidata.org/wiki/Q55643023
        r = row(kind="Q7725634", trait="Q5248657", language="Q1321")
        counts, sources = evidence(r, r, row("P800"), row(language="Q150"))
        self.assertEqual(counts, dict(novel_signal=1, literary_only=0, target_language_novels=1))
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]["route"], ["P50", "P800"])
        self.assertEqual(sources[0]["work_url"], w.BASE + BOOK)

    def test_literary_work_alone(self):
        counts, sources = evidence(row(kind="Q7725634", language="Q1321"))
        self.assertEqual(counts, dict(novel_signal=0, literary_only=1, target_language_novels=0))

    def test_notable_alone(self):
        counts, sources = evidence(row("P800", kind="Q8261"))
        self.assertEqual(sum(counts.values()), 0)
        self.assertEqual(sources[0]["category"], "notable_only")

    def test_genre_or_type_and_no_language(self):
        for field in ("kind", "genre"):
            counts, _ = evidence(row(**{field: "Q8261"}))
            self.assertEqual(counts["novel_signal"], 1)
            self.assertEqual(counts["target_language_novels"], 0)

    def test_unknown_and_empty(self):
        self.assertEqual(evidence()[1], [])
        self.assertEqual(evidence(row())[1][0]["category"], "other")

    def test_reject_foreign_author_and_route(self):
        for bad in (dict(row(), author=uri("Q1")), row("P999")):
            with self.assertRaises(ValueError):
                evidence(bad)

    def test_query(self):
        with self.assertRaises(ValueError):
            w.query([dict(card(), split="test")])
        query = w.query([dict(card(), notes="private")])
        self.assertNotIn("private", query)
        for term in ("P50", "P800", "P136", "P31", "P1552", "P407"):
            self.assertIn("wdt:" + term, query)

    def test_control_failure_preserves_output(self):
        cards = [card(f"Q{i*7+j}", m) for i, m in enumerate(w.LOCALES) for j in range(1, 8)]
        cards[-1] = card()
        with tempfile.TemporaryDirectory() as tmp, patch.object(w, "packet", return_value=({}, {})):
            folder = Path(tmp)
            w.write(folder / "frozen_inputs.json", cards)
            path = folder / "works_dev_v2.json"
            w.write(path, {"old": True})
            with patch("builtins.print"), self.assertRaisesRegex(ValueError, "control failed"):
                w.run(folder, cards, lambda q: {"results": {"bindings": []}})
            self.assertEqual(w.read(path), {"old": True})
