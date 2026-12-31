"""Read from top to bottom: person, market membership, evidence, editorial work."""
from sqlalchemy import (JSON, CheckConstraint, ForeignKey, ForeignKeyConstraint,
                        String, Text, UniqueConstraint)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Author(Base):
    __tablename__ = "authors"
    wikidata_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    # Two current leads lack a usable name. Preserve both without making one up.
    author_name: Mapped[str | None] = mapped_column(String(512))
    name_variants: Mapped[list] = mapped_column(JSON, default=list)
    review_reasons: Mapped[list] = mapped_column(JSON, default=list)
    # Workflow data belongs to the human operator. Refreshes must leave this alone.
    status: Mapped[str] = mapped_column(String(20), default="found")
    __table_args__ = (CheckConstraint(
        "status IN ('found','approved','contacted','replied','onboarded')",
        name="ck_author_status"),)


class AuthorMarket(Base):
    __tablename__ = "author_markets"
    wikidata_id: Mapped[str] = mapped_column(
        ForeignKey("authors.wikidata_id"), primary_key=True)
    market: Mapped[str] = mapped_column(String(80), primary_key=True)
    locale: Mapped[str] = mapped_column(String(24))


def membership_fk():
    # A child must reference an existing author AND that author's actual market.
    return ForeignKeyConstraint(
        ["wikidata_id", "market"],
        ["author_markets.wikidata_id", "author_markets.market"])


class Evidence(Base):
    __tablename__ = "evidence"
    id: Mapped[int] = mapped_column(primary_key=True)
    wikidata_id: Mapped[str] = mapped_column(String(32))
    market: Mapped[str] = mapped_column(String(80))
    source_url: Mapped[str] = mapped_column(Text)
    language_evidence: Mapped[str] = mapped_column(String(40))
    enrichment_status: Mapped[str] = mapped_column(String(32))
    identity_match_status: Mapped[str | None] = mapped_column(String(40))
    # The importer will compute this fingerprint from the canonical source record.
    fingerprint: Mapped[str] = mapped_column(String(64))
    # Preserve nested works, URLs and unverified candidates separately in the snapshot.
    snapshot: Mapped[dict] = mapped_column(JSON)
    __table_args__ = (membership_fk(), UniqueConstraint(
        "wikidata_id", "market", "fingerprint", name="uq_evidence_record"),)


class Draft(Base):
    __tablename__ = "drafts"
    id: Mapped[int] = mapped_column(primary_key=True)
    wikidata_id: Mapped[str] = mapped_column(String(32))
    market: Mapped[str] = mapped_column(String(80))
    # Stable per template or model version and input. Do not include the edited body.
    generation_key: Mapped[str] = mapped_column(String(128))
    original_body: Mapped[str] = mapped_column(Text)
    edited_body: Mapped[str | None] = mapped_column(Text)
    claim_sources: Mapped[list] = mapped_column(JSON, default=list)
    review_status: Mapped[str] = mapped_column(String(16), default="pending")
    __table_args__ = (
        membership_fk(),
        UniqueConstraint("wikidata_id", "market", "generation_key",
                         name="uq_draft_generation"),
        CheckConstraint("review_status IN ('pending','approved','rejected')",
                        name="ck_draft_review"),
    )


class EvidenceEvent(Base):
    """Append a reference only when the imported snapshot changes for a market."""
    __tablename__ = "evidence_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    evidence_id: Mapped[int] = mapped_column(ForeignKey("evidence.id"), index=True)
    # UTC ISO 8601 string: time of import, not the time of the API observation.
    imported_at_utc: Mapped[str] = mapped_column(String(40))
