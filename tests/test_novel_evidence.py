import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src import novel_evidence as n


def card(q="Q1", market="Mexico"):
    return dict(wikidata_id=q, market=market, locale=n.LOCALES[market], split="dev")


def uri(q):
    return {"type": "uri", "value": "http://www.wikidata.org/entity/" + q}


def response(*rows):
    return {"results": {"bindings": list(rows)}}


class NovelTests(unittest.TestCase):
    def test_guard(self):
        for cards in ([dict(card(), split="test")], [card("Q1 }")],
                      [card(), card()], [dict(card(), locale="fr-FR")]):
            with self.assertRaises(ValueError):
                n.query(cards)

    def test_query_minimises(self):
        query = n.query([dict(card(), notes="hidden")])
        self.assertNotIn("hidden", query)
        self.assertIn("wdt:P50 ?author", query)
        self.assertIn("wdt:P31 wd:Q8261", query)
        self.assertIn("OPTIONAL", query)

    def test_count_work_once(self):
        row = dict(author=uri("Q1"), work=uri("Q2"), language=uri("Q1321"))
        works = n.collect([card()], response(row, row, dict(row, language=uri("Q150"))))
        facts, links = n.combine({"target_locale": "es-MX"}, works["Q1"])
        self.assertEqual(facts, dict(target_locale="es-MX", linked_novels=1,
                                     listing_target_language=1))
        self.assertEqual(links, [{"url": n.BASE + "Q2", "languages": ["Q1321", "Q150"]}])

    def test_missing_language_and_missing_work(self):
        rows = response(dict(author=uri("Q1"), work=uri("Q2")))
        groups = n.collect([card(), card("Q3")], rows)
        self.assertEqual(groups, {"Q1": {"Q2": set()}, "Q3": {}})
        self.assertEqual(n.collect([card()], response()), {"Q1": {}})

    def test_bad_response(self):
        for data in (response(dict(author=uri("Q5"), work=uri("Q2"))),
                     response(dict(author=uri("Q1"), work=uri("Q0"))),
                     {"results": {"bindings": {}}}):
            with self.assertRaises(ValueError):
                n.collect([card()], data)

    def test_partial_failure_preserves_previous_file(self):
        cards = [card(f"Q{i*7+j}", m) for i, m in enumerate(n.LOCALES) for j in range(1, 8)]
        with tempfile.TemporaryDirectory() as tmp, patch.object(n, "packet") as packet:
            folder = Path(tmp)
            n.write(folder / "frozen_inputs.json", cards)
            packet.side_effect = lambda c, r: ({"target_locale": c["locale"]}, {})
            fetch = Mock(return_value=response())
            with patch("builtins.print"):
                n.run(folder, cards, fetch)
                self.assertEqual(fetch.call_count, 3)
                path = folder / "novels_dev_v1.json"
                self.assertEqual(len(n.read(path)), 21)
                n.write(path, {"previous": True})
                fetch.side_effect = [response(), TimeoutError()]
                with self.assertRaises(TimeoutError):
                    n.run(folder, cards, fetch)
                self.assertEqual(n.read(path), {"previous": True})
