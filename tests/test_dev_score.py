import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src import dev_score as d

MODEL = "qwen3:1.7b"


def author(q="Q1", writing=True, works=None):
    card = dict(wikidata_id=q, split="dev", market="Mexico", locale="es-MX")
    evidence = dict(**card, source_url=d.BASE + q, enrichment_status="not_selected",
                    language_evidence="writing_confirmed" if writing else "needs_verification")
    lead = dict(wikidata_id=q, evidence=[evidence], notes="secret")
    counts, sources = d.describe(q, works or {}, "es-MX")
    return d.prepare(card, lead, dict(counts=counts, sources=sources))


def reply(score=2, code="writing"):
    return dict(raw=json.dumps(dict(score=score, reason=code)), seconds=1, truncated=False)


class DevTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.session = Mock()
        tags = self.session.get.return_value
        tags.status_code = 200
        tags.json.return_value = {"models": [dict(name=MODEL, digest="model1")]}
        self.rows = {"Q1": author(), "Q2": author("Q2")}
        p = patch("builtins.print")
        p.start()
        self.addCleanup(p.stop)

    def test_minimal_request(self):
        text = json.dumps(d.request(MODEL, author()))
        for forbidden in ("secret", "Q1", "wikidata.org", "notes", "author_name"):
            self.assertNotIn(forbidden, text)

    def test_invalid_outputs(self):
        for raw in ('{}', 'broken', '[]', '{"score":true,"reason":"writing"}',
                    '{"score":1,"score":2,"reason":"writing"}', reply(5)["raw"],
                    reply(1, "novel")["raw"], '{"score":2,"reason":"writing","url":"x"}'):
            self.assertIsNone(d.evaluate(author(), raw)["ai"])

    def test_no_evidence_abstention(self):
        row = author(writing=False)
        self.assertEqual(d.evaluate(row, reply(0, "unknown")["raw"])["ai"], 0)
        self.assertEqual(d.evaluate(row, reply(2, "unknown")["raw"])["status"], "unsupported_score")
        self.assertIsNone(d.evaluate(author(), reply(4)["raw"])["ai"])

    def test_exact_source(self):
        item = dict(route={"P50"}, kind={"Q8261"}, language={"Q1321"}, trait=set(), genre=set())
        row = author(works={"Q9": item})
        out = d.evaluate(row, reply(4, "listed")["raw"])
        self.assertEqual(out["sources"], [d.BASE + "Q9"])
        self.assertEqual((out["baseline"], out["enriched"], out["ai"]), (1, 4, 4))

    def test_wrong_author(self):
        with self.assertRaisesRegex(ValueError, "Mismatched"):
            self.bad_record()

    def bad_record(self):
        card = dict(wikidata_id="Q1", split="dev", market="Mexico", locale="es-MX")
        with patch.object(d, "packet", return_value=({}, {})):
            d.prepare(card, {}, {"sources": [{"author_url": d.BASE+"Q2", "work_url": d.BASE+"Q3"}]})

    @patch("src.dev_score.infer")
    def test_identical_request_separate_citations(self, infer):
        infer.return_value = reply()
        out = d.run(self.path, self.rows, MODEL, self.session)
        self.assertEqual(infer.call_count, 1)
        self.assertEqual(out["Q2"]["sources"], [d.BASE + "Q2"])
        self.assertEqual(out, d.run(self.path, self.rows, MODEL))
        self.assertEqual(out, d.run(self.path, self.rows, MODEL, self.session))
        self.assertEqual(infer.call_count, 1)

    @patch("src.dev_score.infer")
    def test_recover_and_refuse_model_change(self, infer):
        self.rows["Q2"] = author("Q2", False)
        infer.side_effect = [reply(), TimeoutError(), reply(0, "unknown")]
        with self.assertRaises(TimeoutError):
            d.run(self.path, self.rows, MODEL, self.session)
        self.assertFalse((self.path / "dev_scores_v1.json").exists())
        model = self.session.get.return_value.json.return_value["models"][0]
        model["digest"] = "changed"
        with self.assertRaisesRegex(ValueError, "changed model"):
            d.run(self.path, self.rows, MODEL, self.session)
        model["digest"] = "model1"
        out = d.run(self.path, self.rows, MODEL, self.session)
        self.assertEqual(out["Q2"]["ai"], 0)
        self.assertEqual(infer.call_count, 3)

    @patch("src.dev_score.infer")
    def test_stale_and_corrupted_cache(self, infer):
        infer.return_value = reply()
        d.run(self.path, self.rows, MODEL, self.session)
        with self.assertRaisesRegex(ValueError, "mismatch"):
            d.run(self.path, {"Q1": author()}, MODEL)
        path = self.path / "dev_calls_v1.json"
        obj = d.read(path)
        next(iter(obj["calls"].values()))["reply"]["raw"] = "altered"
        d.write(path, obj)
        with self.assertRaisesRegex(ValueError, "Damaged"):
            d.run(self.path, self.rows, MODEL)

    def test_truncation(self):
        res = self.session.post.return_value
        res.status_code = 200
        res.json.return_value = dict(done=True, done_reason="length", message=dict(content=reply()["raw"]))
        out = d.run(self.path, self.rows, MODEL, self.session)
        self.assertEqual(out["Q1"]["status"], "truncated")
        self.assertIsNone(out["Q1"]["ai"])

    def test_no_held_out_rows(self):
        with patch.object(d, "workspace", return_value=(self.path, [dict(wikidata_id="Q1", split="test")])):
            with self.assertRaises(ValueError):
                d.load_rows()

    @patch("src.dev_score.infer")
    def test_tied_top_ten(self, infer):
        infer.return_value = reply()
        rows = {f"Q{i}": author(f"Q{i}") for i in range(1, 22)}
        with patch("builtins.print") as log:
            d.run(self.path, rows, MODEL, self.session)
            log.assert_any_call("baseline", "overlap with AI:", 10, "/10")

    @patch("src.dev_score.infer")
    def test_load_frozen_dev_only(self, infer):
        cards = []
        frozen = []
        saved = {}
        for market, locale in d.LOCALES.items():
            for _ in range(7):
                q = f"Q{len(cards)+1}"
                card = dict(wikidata_id=q, market=market, locale=locale, split="dev")
                cards.append(card)
                evidence = dict(**card, source_url=d.BASE+q, enrichment_status="not_selected",
                                language_evidence="writing_confirmed")
                frozen.append(dict(wikidata_id=q, evidence=[evidence]))
                counts, sources = d.describe(q, {}, locale)
                saved[q] = dict(counts=counts, sources=sources)
        frozen.append(dict(wikidata_id="Q999"))
        d.write(self.path / "frozen_inputs.json", frozen)
        path = self.path / "works_dev_v2.json"
        d.write(path, saved)
        with patch.object(d, "workspace", return_value=(self.path, cards)):
            folder, rows = d.load_rows()
            infer.return_value = reply()
            out = d.run(folder, rows, MODEL, self.session)
            self.assertEqual(set(out), set(saved))
            self.assertEqual(infer.call_count, 3)
            saved["Q999"] = saved["Q1"]
            d.write(path, saved)
            with self.assertRaisesRegex(ValueError, "IDs"):
                d.load_rows()
