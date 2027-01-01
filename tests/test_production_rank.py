"""Offline tests, fake Wikidata and disposable SQLite."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError

from src import production_rank as p, work_evidence as w, dev_score as d
from src.database.connection import build_engine, session_factory
from src.database.models import Base, Author, Draft
from src.database.rankings import RankedLead, queue

CFG = dict(markets={"mx":dict(country="Mexico",locale="es-MX"),
                    "fr":dict(country="France",locale="fr-FR")},ranking=dict(batch_size=10))


def lead(q="Q1"):
    e = dict(wikidata_id=q,market="Mexico",locale="es-MX",source_url=w.BASE+q,
             language_evidence="needs_verification",enrichment_status="not_selected")
    return dict(wikidata_id=q,author_name="Demo",name_variants=[],markets=["Mexico"],
                review_reasons=[],evidence=[e])


def uri(q):
    return dict(type="uri", value="http://www.wikidata.org/entity/"+q)


def response(*rows):
    return {"results":{"bindings":list(rows)}}


NOVEL = dict(author=uri("Q1"),work=uri("Q900"),route=dict(value="P50"),
             language=uri("Q1321"),trait=uri("Q5248657"),kind=uri("Q7725634"))


class ProductionTests(unittest.TestCase):
    def setUp(self):
        self.engine = build_engine("sqlite:///:memory:")
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.factory = session_factory(self.engine)
        self.leads = [lead(),lead("Q2")]
        self.fetch = Mock(return_value=response(NOVEL,NOVEL))
        self.rows = p.rank(self.leads,CFG,self.fetch)

    def save(self):
        return p.commit_batch(self.engine,self.leads,CFG,self.rows)

    def test_frozen_logic_parity(self):
        cards = [dict(wikidata_id="Q1",market="Mexico",locale="es-MX",split="dev")]
        self.assertEqual(w.query(cards),p.query(["Q1"]))
        raw = response(NOVEL,dict(NOVEL,route=dict(value="P800")),dict(NOVEL,work=uri("Q99"),trait=uri("Q1")))
        data = w.collect(cards,raw)
        self.assertEqual(p.collect(["Q1"],raw),data)
        counts, sources = w.describe("Q1",data["Q1"],"es-MX")
        row = d.prepare(cards[0],lead(),dict(counts=counts,sources=sources))
        result = p.market_score("Q1",lead()["evidence"][0],data["Q1"])
        self.assertEqual(result["links"],row["links"])
        self.assertEqual(result["score"],d.scores(row)[1])

    def test_all_six_points(self):
        e = self.leads[0]["evidence"][0]
        e.update(language_evidence="writing_confirmed",enrichment_status="checked",
                 identity_match_status="verified_cross_id",reverse_wikidata_id="Q1",
                 works=[dict(title="Demo",source_url="https://openlibrary.org/works/OL1W")])
        raw = response(NOVEL,dict(NOVEL,work=uri("Q2"),trait=uri("Q1")))
        self.assertEqual(p.rank(self.leads,CFG,lambda *_:raw)[0]["score"],6)

    def test_batching_and_order(self):
        leads = [lead("Q"+str(i)) for i in range(1,24)]
        self.fetch.reset_mock()
        self.fetch.return_value=response()
        result=p.rank(leads,CFG,self.fetch)
        self.assertEqual(self.fetch.call_count,3)
        self.assertEqual(result,p.rank(leads[::-1],CFG,self.fetch))

    def test_one_place_no_market_mixing(self):
        a = self.leads[0]
        a["markets"].append("France")
        a["evidence"].append(dict(a["evidence"][0],market="France",locale="fr-FR"))
        result = p.rank(self.leads,CFG,self.fetch)
        self.assertEqual(len(result),2)
        self.assertEqual(result[0]["market"],"Mexico")
        self.assertEqual(result[0]["markets"]["France"]["score"],2)
        self.assertEqual(result[0]["score"],3)

    def test_notable_only(self):
        other = dict(NOVEL,route=dict(value="P800"))
        result = p.rank(self.leads,CFG,lambda *_:response(other))
        self.assertEqual(sum(r["score"] for r in result),0)

    def test_bad_inputs(self):
        with self.assertRaises(ValueError):
            p.collect(["Q1"],response(dict(NOVEL,author=uri("Q99"))))
        with self.assertRaises(ValueError):
            p.rank([lead(),lead()],CFG,self.fetch)
        with self.assertRaises(ValueError):
            p.query(["Q1 }"])

    def test_preserves_draft_and_status(self):
        self.save()
        with self.factory.begin() as s:
            s.get(Author,"Q1").status="approved"
            s.add(Draft(wikidata_id="Q1",market="Mexico",generation_key="test",
                        original_body="original",edited_body="edited",review_status="approved"))
        self.save()
        with self.factory() as s:
            self.assertEqual(s.scalar(select(func.count()).select_from(RankedLead)),2)
            self.assertEqual(s.scalar(select(Draft)).edited_body,"edited")
            self.assertEqual(queue(s)[0]["status"],"approved")
            self.assertIn("existing_draft",queue(s)[0]["review_flags"])

    def test_rollback_on_failed_insert(self):
        self.save()
        self.leads[0]["author_name"]="Changed"
        self.rows[1]["position"]=1
        with self.assertRaises(IntegrityError):
            self.save()
        with self.factory() as s:
            self.assertEqual(s.get(Author,"Q1").author_name,"Demo")
            self.assertEqual(len(queue(s)),2)

    def test_reactivate_prior_snapshot(self):
        original = self.rows
        self.save()
        self.rows=p.rank(self.leads,CFG,lambda *_:response())
        self.save()
        self.rows=original
        self.save()
        with self.factory() as s:
            self.assertEqual(s.scalar(select(func.count()).select_from(RankedLead)),4)
            self.assertEqual(queue(s)[0]["score"],3)

    def test_failed_work_fetch_precedes_db(self):
        with patch.object(p,"rank",side_effect=TimeoutError),patch.object(p,"build_engine") as engine:
            with self.assertRaises(TimeoutError):
                p.persist_ranked(self.leads,CFG,None)
            engine.assert_not_called()

    def test_missing_name_and_export(self):
        self.leads[1]["author_name"]=None
        self.save()
        with tempfile.TemporaryDirectory() as tmp:
            p.export(self.engine,Path(tmp))
            data=json.loads((Path(tmp)/"research_queue.json").read_text(encoding="utf-8"))
            self.assertIn("missing_name",data["rows"][1]["review_flags"])
            self.assertEqual(data["rows"][0]["links"]["novel"],[w.BASE+"Q900"])

    def test_pipeline_entry_and_backup(self):
        import sys
        import importlib
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"config.yaml").write_text(json.dumps(dict(CFG, paths=dict(
                raw="raw",processed="processed",cache="cache"))),encoding="utf-8")
            with patch.object(sys,"path",[str(Path(p.__file__).parent),*sys.path]):
                pipe=importlib.import_module("pipeline")
            url="sqlite:///"+(root/"temp.db").as_posix()
            db=build_engine(url)
            Base.metadata.create_all(db, tables=[t for t in Base.metadata.sorted_tables
                if t.name not in ("ranked_leads","active_ranking")])
            original=p.rank
            try:
                with patch.object(p,"ROOT",root):
                    p.backup(db)
                self.assertEqual(len(list((root/"data/backups").glob("*.db"))),1)
                with patch.object(pipe,"ROOT",root), patch.object(pipe,"load_dotenv"), \
                     patch.object(pipe,"discover",return_value=[]),patch.object(pipe,"enrich",return_value=[]), \
                     patch.object(pipe,"run_cleaning",return_value=self.leads), \
                     patch.object(p,"build_engine",return_value=db), \
                     patch.object(p,"rank",side_effect=lambda a,c:original(a,c,self.fetch)):
                    pipe.main()
                    path=root/"processed/research_queue.json"
                    before=path.read_bytes()
                    pipe.main()
                    self.assertEqual(before,path.read_bytes())
            finally:
                db.dispose()
