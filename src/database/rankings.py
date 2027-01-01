"""Versioned ranking snapshots. The surrounding transaction owns all writes."""
from datetime import datetime, timezone

from sqlalchemy import JSON, String, UniqueConstraint, CheckConstraint, select
from sqlalchemy.orm import Mapped, mapped_column

from .models import Base, Author, Draft, membership_fk
from .repositories import current_evidence, fingerprint


class RankedLead(Base):
    __tablename__ = "ranked_leads"
    snapshot: Mapped[str] = mapped_column(String(64), primary_key=True)
    wikidata_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    market: Mapped[str] = mapped_column(String(80))
    position: Mapped[int]
    score: Mapped[int]
    version: Mapped[str] = mapped_column(String(40))
    created_utc: Mapped[str] = mapped_column(String(40))
    details: Mapped[dict] = mapped_column(JSON)
    __table_args__ = (membership_fk(), UniqueConstraint("snapshot", "position"),
                      CheckConstraint("score BETWEEN 0 AND 6 AND position > 0"))


class ActiveRanking(Base):
    __tablename__ = "active_ranking"
    id: Mapped[int] = mapped_column(primary_key=True)
    snapshot: Mapped[str] = mapped_column(String(64))
    size: Mapped[int]
    __table_args__ = (CheckConstraint("id = 1 AND size > 0"),)


def publish(session, snapshot, version, rows):
    if not rows:
        raise ValueError("Refusing an empty ranking")
    existing = list(session.scalars(select(RankedLead).where(
        RankedLead.snapshot == snapshot).order_by(RankedLead.position)))
    if existing:
        if [item.details for item in existing] != rows:
            raise ValueError("Stored snapshot disagrees with inputs")
    else:
        stamp = datetime.now(timezone.utc).isoformat()
        for r in rows:
            session.add(RankedLead(snapshot=snapshot, version=version, created_utc=stamp,
                                   wikidata_id=r["wikidata_id"], market=r["market"],
                                   score=r["score"], position=r["position"], details=r))
    session.flush()
    active = session.get(ActiveRanking, 1)
    if active is None:
        session.add(ActiveRanking(id=1, snapshot=snapshot, size=len(rows)))
    else:
        active.snapshot, active.size = snapshot, len(rows)
    session.flush()
    return "reused" if existing else "created"


def queue(session):
    """Refresh workflow information on each read. No automatic outreach."""
    active = session.get(ActiveRanking, 1)
    if active is None:
        raise ValueError("No active queue")
    items = session.scalars(select(RankedLead).where(
        RankedLead.snapshot == active.snapshot).order_by(RankedLead.position)).all()
    if len(items) != active.size:
        raise ValueError("Incomplete snapshot")
    drafted = set(session.scalars(select(Draft.wikidata_id)))
    result = []
    for item in items:
        author = session.get(Author, item.wikidata_id)
        r = item.details
        flags = set(author.review_reasons)
        if not author.author_name:
            flags.add("missing_name")
        if author.status != "found":
            flags.add("workflow_started")
        if item.wikidata_id in drafted:
            flags.add("existing_draft")
        if "writing" not in r["links"]:
            flags.add("verify_language")
        if "novel" not in r["links"]:
            flags.add("verify_fiction")
        for market, facts in r["markets"].items():
            last = current_evidence(session, item.wikidata_id, market)
            if last is None or fingerprint(last.snapshot) != facts["input_id"]:
                flags.add("stale_evidence")
        result.append(dict(**r, status=author.status, review_flags=sorted(flags)))
    return result
