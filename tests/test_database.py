"""Synthetic examples only. Every test starts with a fresh in-memory SQLite DB."""
import unittest

from sqlalchemy.exc import IntegrityError

from src.database.connection import build_engine, session_factory
from src.database.models import Base, Author, AuthorMarket, Evidence, Draft


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.engine = build_engine("sqlite:///:memory:")
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.factory = session_factory(self.engine)
        with self.factory.begin() as session:
            session.add(Author(wikidata_id="Q1", author_name=None))
            session.flush()
            session.add(AuthorMarket(wikidata_id="Q1", market="Mexico", locale="es-MX"))

    def rejected(self, row):
        with self.assertRaises(IntegrityError):
            with self.factory.begin() as session:
                session.add(row)

    def draft(self, **changes):
        data = dict(wikidata_id="Q1", market="Mexico", generation_key="template-1",
                    original_body="Example", edited_body="Edited")
        return Draft(**{**data, **changes})

    def test_multiple_markets_allowed_but_no_duplicate_pair(self):
        with self.factory.begin() as session:
            session.add(AuthorMarket(wikidata_id="Q1", market="France", locale="fr-FR"))
        self.rejected(AuthorMarket(wikidata_id="Q1", market="Mexico", locale="es-MX"))

    def test_wrong_market_rejected(self):
        self.rejected(self.draft(market="Germany"))

    def test_invalid_status_rejected(self):
        self.rejected(Author(wikidata_id="Q2", status="invented"))
        self.rejected(self.draft(review_status="onboarded"))

    def test_repeated_setup_keeps_edit_and_review(self):
        with self.factory.begin() as session:
            draft = self.draft(review_status="rejected")
            session.add(draft)
        Base.metadata.create_all(self.engine)
        with self.factory() as session:
            stored = session.get(Draft, draft.id)
            self.assertEqual((stored.edited_body, stored.review_status), ("Edited", "rejected"))
            self.assertEqual(session.get(Author, "Q1").status, "found")
            self.assertIsNone(session.get(Author, "Q1").author_name)

    def test_duplicate_draft_rejected(self):
        with self.factory.begin() as session:
            session.add(self.draft())
        self.rejected(self.draft(edited_body="Different edit"))

    def test_repeated_evidence_rejected(self):
        fields = dict(wikidata_id="Q1", market="Mexico", source_url="https://example.org",
                      language_evidence="needs_verification", enrichment_status="not_selected",
                      fingerprint="a"*64, snapshot={"works": [], "engagement": None})
        with self.factory.begin() as session:
            session.add(Evidence(**fields))
        self.rejected(Evidence(**fields))

    def test_failed_transaction_rolls_back(self):
        with self.assertRaises(IntegrityError):
            with self.factory.begin() as session:
                session.add(Author(wikidata_id="Q2"))
                session.flush()
                session.add(self.draft(market="Germany"))
        with self.factory() as session:
            self.assertIsNone(session.get(Author, "Q2"))
