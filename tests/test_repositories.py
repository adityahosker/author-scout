"""Synthetic records only. Never opens the user's authors.db."""
import unittest
from src.database.connection import build_engine, session_factory
from src.database.models import Base, Draft
from src.database.repositories import (counts, discard_unreviewed_draft, get_author,
    import_leads, market_counts, update_status)


def lead(qid="Q1", name="Demo"):
    evidence = dict(wikidata_id=qid, market="Mexico", locale="es-MX",
                    language_evidence="needs_verification", source_url="https://www.wikidata.org/wiki/"+qid,
                    enrichment_status="not_selected", works=[], engagement=None, status="found")
    return dict(wikidata_id=qid, author_name=name, markets=["Mexico"], name_variants=[],
                review_reasons=[], status="found", evidence=[evidence])


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        engine = build_engine("sqlite:///:memory:")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.factory = session_factory(engine)

    def load(self, *rows):
        with self.factory.begin() as session:
            return import_leads(session, list(rows))

    def test_repeat_even_after_key_reordering(self):
        row = lead()
        self.load(row)
        row["evidence"][0] = dict(reversed(list(row["evidence"][0].items())))
        result = self.load(row)
        self.assertEqual(result["evidence_reused"], 1)
        with self.factory() as s:
            self.assertEqual(counts(s), dict(authors=1, author_markets=1, evidence=1, drafts=0, evidence_events=1))

    def test_protect_human_decisions(self):
        self.load(lead())
        with self.factory.begin() as s:
            update_status(s, "Q1", "found", "approved")
            draft = Draft(wikidata_id="Q1", market="Mexico", generation_key="demo",
                          original_body="Old", edited_body="Edited", review_status="approved")
            s.add(draft)
        self.load(lead(name="New label"))
        with self.factory() as s:
            a = get_author(s, "Q1")
            self.assertEqual((a.author_name, a.status), ("New label", "approved"))
            d = s.get(Draft, draft.id)
            self.assertEqual((d.review_status, d.edited_body), ("approved", "Edited"))

    def test_invalid_last_record_rolls_back(self):
        wrong = lead("Q2")
        wrong["evidence"][0]["wikidata_id"] = "Q9"
        with self.assertRaises(ValueError):
            self.load(lead(), wrong)
        with self.factory() as s:
            self.assertEqual(sum(counts(s).values()), 0)

    def test_changed_evidence_keeps_history(self):
        self.load(lead())
        row = lead()
        row["evidence"][0]["engagement"] = {"ratings_count": 0}
        self.load(row)
        with self.factory() as s:
            self.assertEqual(counts(s)["evidence"], 2)
            self.assertEqual(market_counts(s), {"Mexico": 1})

    def test_multiple_markets_and_missing_name(self):
        row = lead(name=None)
        row["markets"].append("France")
        row["evidence"].append(dict(row["evidence"][0], market="France", locale="fr-FR"))
        self.load(row)
        with self.factory() as s:
            self.assertIsNone(get_author(s, "Q1").author_name)
            self.assertEqual(market_counts(s), {"France": 1, "Mexico": 1})

    def test_discard_only_unused_drafts(self):
        self.load(lead())
        with self.factory.begin() as s:
            for key, edit in [("a", None), ("b", "Edited")]:
                s.add(Draft(wikidata_id="Q1", market="Mexico", generation_key=key,
                            original_body="Draft", edited_body=edit))
        with self.factory.begin() as s:
            discard_unreviewed_draft(s, 1)
            with self.assertRaises(ValueError):
                discard_unreviewed_draft(s, 2)
        with self.factory() as s:
            self.assertEqual(counts(s)["drafts"], 1)

    def test_new_lead_ignores_incoming_status(self):
        row = lead()
        row["status"] = "onboarded"
        self.load(row)
        with self.factory() as s:
            self.assertEqual(get_author(s, "Q1").status, "found")
