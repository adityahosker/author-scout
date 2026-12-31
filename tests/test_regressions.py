"""4B.1 regression cases. Run with python -m unittest discover -s tests -v."""
from copy import deepcopy
import hashlib
import unittest

from sqlalchemy import select

from src.database.connection import build_engine, session_factory
from src.database.models import Author, AuthorMarket, Base, Draft, Evidence, EvidenceEvent
from src.database.repositories import (canonical, counts, current_evidence,
    discard_unreviewed_draft, get_author, import_leads, update_status)


def sample(qid="Q1", rating=70):
    row = dict(wikidata_id=qid, market="Mexico", locale="es-MX",
               language_evidence="writing_confirmed", enrichment_status="checked",
               source_url=f"https://www.wikidata.org/wiki/{qid}",
               works=[{"title": "Z", "subjects": ["z", "a"]}, {"title": "A"}],
               engagement={"ratings_count": rating})
    return dict(wikidata_id=qid, author_name="Demo", markets=["Mexico"],
                name_variants=[], review_reasons=[], evidence=[row])


class RegressionTests(unittest.TestCase):
    def setUp(self):
        engine = build_engine("sqlite:///:memory:")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.factory = session_factory(engine)

    def load(self, *leads):
        with self.factory.begin() as session:
            return import_leads(session, list(leads), {"Mexico":"es-MX", "France":"fr-FR"})

    def test_invalid_qid_even_if_source_agrees(self):
        for bad in ["Q0", "Q01", "q12", "Q-9", "Q1x", "Q"+"9"*32]:
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "Invalid Wikidata ID"):
                self.load(sample(bad))

    def test_wrong_author_url_or_domain(self):
        for url in ["https://www.wikidata.org/wiki/Q999", "https://example.org/wiki/Q1",
                    "https://www.wikidata.org/wiki/Q1/other"]:
            row = sample()
            row["evidence"][0]["source_url"] = url
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, "source URL"):
                self.load(row)

    def test_missing_url_and_blank_market(self):
        for key in ["source_url", "market"]:
            row = sample()
            row["evidence"][0][key] = " "
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "missing evidence"):
                self.load(row)

    def test_wrong_configured_locale(self):
        row = sample()
        row["evidence"][0]["locale"] = "de-DE"
        with self.assertRaisesRegex(ValueError, "locale mismatch"):
            self.load(row)

    def test_late_duplicate_rolls_back_events_too(self):
        self.load(sample())
        with self.assertRaisesRegex(ValueError, "duplicate lead"):
            self.load(sample(rating=75), sample("Q2"), sample("Q2"))
        with self.factory() as s:
            self.assertEqual(counts(s)["evidence_events"], 1)
            self.assertIsNone(get_author(s, "Q2"))
            self.assertEqual(current_evidence(s,"Q1","Mexico").snapshot["engagement"]["ratings_count"],70)

    def test_reordering_only(self):
        row = sample()
        original = deepcopy(row)
        self.load(row)
        books = row["evidence"][0]["works"]
        books[0]["subjects"].reverse()
        books.reverse()
        stats = self.load(row)
        self.assertEqual((stats["events_added"], stats["evidence_added"]), (0, 0))
        with self.factory() as s:
            self.assertEqual(current_evidence(s,"Q1","Mexico").snapshot, original["evidence"][0])

    def test_return_to_previous_value_and_repeat(self):
        for rating in [70, 75, 70, 70]:
            self.load(sample(rating=rating))
        with self.factory() as s:
            history = s.scalars(select(EvidenceEvent).order_by(EvidenceEvent.id)).all()
            self.assertEqual(len(history), 3)
            self.assertEqual(history[0].evidence_id, history[2].evidence_id)
            self.assertEqual(counts(s)["evidence"], 2)
            self.assertEqual(current_evidence(s,"Q1","Mexico").snapshot["engagement"]["ratings_count"], 70)

    def test_legacy_fingerprint_survives_first_import(self):
        row = sample()["evidence"][0]
        old = hashlib.sha256(canonical(row).encode()).hexdigest()
        with self.factory.begin() as s:
            s.add(Author(wikidata_id="Q1", status="replied"))
            s.flush()
            s.add(AuthorMarket(wikidata_id="Q1",market="Mexico",locale="es-MX"))
            s.flush()
            s.add(Evidence(wikidata_id="Q1",market="Mexico",snapshot=row,fingerprint=old,
                source_url=row["source_url"],language_evidence="writing_confirmed",
                enrichment_status="checked"))
        stats = self.load(sample())
        self.assertEqual((stats["events_added"], stats["evidence_added"]), (1,0))
        with self.factory() as s:
            self.assertEqual(current_evidence(s,"Q1","Mexico").fingerprint, old)
            self.assertEqual(get_author(s,"Q1").status,"replied")

    def test_competing_observations_in_one_batch(self):
        row = sample()
        row["evidence"].extend(sample(rating=75)["evidence"])
        with self.assertRaisesRegex(ValueError, "competing evidence"):
            self.load(row)

    def test_markets_have_independent_current_values(self):
        row = sample()
        row["markets"].append("France")
        row["evidence"].append(dict(sample(rating=12)["evidence"][0], market="France",locale="fr-FR"))
        self.load(row)
        self.load(sample(rating=75))
        with self.factory() as s:
            self.assertEqual(current_evidence(s,"Q1","France").snapshot["engagement"]["ratings_count"],12)

    def test_skipping_and_reversing_steps(self):
        self.load(sample())
        with self.factory.begin() as s:
            with self.assertRaises(ValueError):
                update_status(s,"Q1","found","onboarded")
            update_status(s,"Q1","found","approved")
            with self.assertRaises(ValueError):
                update_status(s,"Q1","approved","found")

    def test_missing_and_stale_status(self):
        self.load(sample())
        with self.factory.begin() as s:
            for qid in ["Q1","Q999"]:
                with self.subTest(qid=qid), self.assertRaises(ValueError):
                    update_status(s,qid,"approved","contacted")

    def test_all_real_transitions_survive_refresh(self):
        self.load(sample())
        states = ["found","approved","contacted","replied","onboarded"]
        for before,after in zip(states,states[1:]):
            with self.factory.begin() as s:
                update_status(s,"Q1",before,after)
            self.load(sample())
            with self.factory() as s:
                self.assertEqual(get_author(s,"Q1").status,after)

    def test_no_deletion_of_reviewed_draft_without_edits(self):
        self.load(sample())
        with self.factory.begin() as s:
            for decision in ("approved","rejected"):
                draft = Draft(wikidata_id="Q1", market="Mexico", generation_key=decision,
                              original_body="Example", review_status=decision)
                s.add(draft)
                s.flush()
                with self.assertRaises(ValueError):
                    discard_unreviewed_draft(s,draft.id)
