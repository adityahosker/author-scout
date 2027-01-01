import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src import final_eval as f
from src.labeling import prepare


class MetricTests(unittest.TestCase):
    def test_wilson(self):
        self.assertEqual(f.wilson(7), [0.3968, 0.8922])
        self.assertEqual(f.wilson(0)[0], 0)
        self.assertEqual(f.wilson(10)[1], 1)

    def test_fewer_than_ten(self):
        p = {str(i): dict(ai=0 if i < 6 else None) for i in range(30)}
        r = f.compare(p, dict.fromkeys(p, "Q"), dict.fromkeys(p, "France"), "ai")
        self.assertIsNone(r["precision"])
        self.assertEqual((r["empty"], r["verified_per_ten_slots"]), (4, .6))

    def test_tie_extremes(self):
        p = {str(i): dict(ai=3 if i < 8 else 2) for i in range(13)}
        labels = {q: "Q" if int(q)<11 else "U" for q in p}
        r = f.compare(p, labels, dict.fromkeys(p, "Mexico"), "ai")
        self.assertEqual(r["tie_hits"], [8, 10])
        self.assertEqual(r["slots"], 2)
        self.assertEqual(r["unknown_range"][1], 1)
        self.assertEqual(r, f.compare(dict(reversed(list(p.items()))), labels, dict.fromkeys(p,"Mexico"), "ai"))

    def test_mixed_labels(self):
        p = {str(i): dict(ai=30-i) for i in range(30)}
        labels = {q: ("U" if int(q)==0 else "N" if int(q)==1 else "Q" if int(q)<23 else "U") for q in p}
        r = f.compare(p, labels, dict.fromkeys(p,"Germany"), "ai")
        self.assertEqual(r["vs_random_pp"], 10)
        self.assertEqual(r["unknown_range"], [.8,.9])
        self.assertEqual(r["tie_hits"], [8,8])


class FlowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in (*f.holdout.FILES, "src/final_eval.py"):
            path = self.root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text("mock")
        markets = f.works.LOCALES
        f.write(self.root / "config.yaml", dict(paths=dict(processed="data"),
                llm=dict(model="qwen3:1.7b"), markets={m: dict(country=m,locale=l) for m,l in markets.items()}))
        folder = self.root / "data" / "review_v1"
        leads = []
        for i in range(51):
            q = f"Q{i+1}"
            m = list(markets)[i%3]
            row = dict(wikidata_id=q, market=m, locale=markets[m], language_evidence="writing_confirmed",
                       enrichment_status="not_selected", source_url=f.works.BASE+q)
            leads.append(dict(wikidata_id=q, evidence=[row]))
        prepare(folder, leads, markets)
        f.write(folder/"dev_calls_v1.json", {"model_id":"abc"})
        self.folder, self.cards = f.holdout.setup(self.root, True)
        for c in self.cards:
            f.holdout.save(self.folder,c,f.digest(None),dict.fromkeys(f.holdout.FIELDS,"Yes"),
                           ["https://example.org/test"],"Private manual note for simulated review.",12,True)
        self.fetch = Mock(return_value={"results":{"bindings":[]}})
        self.session = Mock()
        tags = self.session.get.return_value
        tags.status_code = 200
        tags.json.return_value = {"models":[dict(name="qwen3:1.7b",digest="abc")]}
        self.reply = dict(raw='{"score":2,"reason":"writing"}', seconds=2, truncated=False)

    def ready(self):
        f.holdout.seal(self.folder,self.cards)
        folder,cards,self.out,self.spec,self.sig = f.context(self.root)
        rows,info = f.inputs(folder,cards,self.out,self.sig,self.fetch)
        return self.out,rows,self.spec,info

    def test_unsealed(self):
        with self.assertRaises(ValueError):
            f.context(self.root)

    def test_frozen_evidence(self):
        args = self.ready()
        self.assertEqual(len(args[1]),30)
        f.inputs(self.folder,self.cards,self.out,self.sig,self.fetch)
        self.assertEqual(self.fetch.call_count,3)
        self.assertTrue(all(c["split"]=="test" for c in self.cards))
        test_ids = {c["wikidata_id"] for c in self.cards}
        for call in self.fetch.call_args_list:
            import re
            self.assertTrue(set(re.findall(r"wd:(Q[0-9]+)",call.args[0])) <= test_ids)
        (self.out/"France.json").unlink()
        with self.assertRaises(ValueError):
            f.inputs(self.folder,self.cards,self.out,self.sig,self.fetch)

    @patch("src.dev_score.infer")
    def test_resume_and_offline_report(self,infer):
        args = self.ready()
        infer.side_effect = [self.reply, TimeoutError(), self.reply, self.reply]
        with patch.object(f.holdout,"load",side_effect=AssertionError):
            with self.assertRaises(TimeoutError):
                f.predict(*args,self.session)
            data = f.predict(*args,self.session)
            self.assertEqual(data,f.predict(*args))
        self.assertEqual(infer.call_count,4)
        for call in infer.call_args_list:
            self.assertNotIn("Private manual",str(call.args[1]))
        with patch("builtins.print"):
            r = f.report(self.folder,self.cards,self.out,data,args[-1])
            self.assertEqual(r,f.report(self.folder,self.cards,self.out,data,args[-1]))
        self.assertEqual(r["seconds_per_Q"],12)
        self.assertEqual(r["methods"]["ai"]["precision"],1)

    def test_wrong_model(self):
        args = self.ready()
        self.session.get.return_value.json.return_value = {"models":[]}
        with self.assertRaisesRegex(ValueError,"model"):
            f.predict(*args,self.session)
        self.session.post.assert_not_called()

    @patch("src.dev_score.infer")
    def test_invalid_retained(self,infer):
        args = self.ready()
        infer.return_value = dict(self.reply, raw="bad")
        data = f.predict(*args,self.session)
        self.assertTrue(all(r["status"]=="invalid" for r in data["results"].values()))
        self.assertEqual(data,f.predict(*args,self.session))
        self.assertEqual(infer.call_count,3)
        path = self.out/"predictions.json"
        obj = f.read(path)
        obj["data"]["inference_s"] = 500
        f.write(path,obj)
        with self.assertRaisesRegex(ValueError,"Changed"):
            f.predict(*args)

    @patch("src.dev_score.infer")
    def test_changed_labels(self,infer):
        args = self.ready()
        infer.return_value = self.reply
        data = f.predict(*args,self.session)
        path = next((self.folder/"decisions").glob("*.json"))
        f.write(path,dict(f.read(path), reason="Changed after sealing."))
        with self.assertRaisesRegex(ValueError,"Sealed"):
            f.report(self.folder,self.cards,self.out,data,args[-1])

    def test_three_cli_stages(self):
        f.holdout.seal(self.folder,self.cards)
        resp = self.session.post.return_value
        resp.status_code = 200
        resp.json.return_value = dict(done=True, message=dict(content=self.reply["raw"]))
        ctx = f.context(self.root)
        with patch.object(f,"ROOT",self.root), patch.object(f,"context",return_value=ctx), \
                patch.object(f,"fetch_wikidata",self.fetch), patch.object(f.requests,"Session") as sessions, \
                patch("builtins.print"):
            sessions.return_value.__enter__.return_value = self.session
            for stage in ("prepare","score","report","report"):
                with patch("sys.argv",["final_eval",stage]):
                    f.main()
        self.assertEqual(self.session.post.call_count,3)
        self.assertEqual(self.fetch.call_count,3)
        self.assertTrue((self.folder/"evaluation_v1"/"report.json").exists())
