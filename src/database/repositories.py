"""Author Scout 4B. The caller owns the transaction. No function here commits."""
import hashlib
import json
import re
from collections import Counter

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Author, AuthorMarket, Draft, Evidence


def get_author(session: Session, qid: str):
    """Find by primary key. A missing author returns None."""
    return session.get(Author, qid)


def market_counts(session: Session):
    """Join on the author ID. Count associations, never multiply by work count."""
    query = (select(AuthorMarket.market, func.count(Author.wikidata_id))
             .select_from(AuthorMarket)
             .join(Author, Author.wikidata_id == AuthorMarket.wikidata_id)
             .group_by(AuthorMarket.market).order_by(AuthorMarket.market))
    return dict(session.execute(query).all())


def counts(session: Session):
    return {table.__tablename__: session.scalar(select(func.count()).select_from(table))
            for table in (Author, AuthorMarket, Evidence, Draft)}


def update_status(session: Session, qid: str, expected: str, new: str):
    """Separate explicit workflow action. Never called by the importer."""
    transitions = {"found": "approved", "approved": "contacted",
                   "contacted": "replied", "replied": "onboarded"}
    author = get_author(session, qid)
    if author is None or author.status != expected or transitions.get(expected) != new:
        raise ValueError("Missing author, stale status or invalid transition")
    author.status = new


def discard_unreviewed_draft(session: Session, draft_id: int):
    """Explicit delete helper for unused drafts. No CLI path invokes this."""
    draft = session.get(Draft, draft_id)
    if draft is None or draft.review_status != "pending" or draft.edited_body is not None:
        raise ValueError("Only an existing, unedited pending draft may be discarded")
    session.delete(draft)


def validate(lead):
    """Check identity and scope before attaching evidence to a person."""
    if not isinstance(lead, dict):
        raise ValueError("Each lead must be an object")
    qid = lead["wikidata_id"]
    if not isinstance(qid, str) or not re.fullmatch(r"Q[1-9][0-9]{0,30}", qid):
        raise ValueError("Invalid Wikidata ID")
    name = lead["author_name"]
    if name is not None and (not isinstance(name, str) or not name.strip()):
        raise ValueError(f"{qid}: expected a name or null")
    for key in ("name_variants", "review_reasons", "markets", "evidence"):
        if not isinstance(lead[key], list):
            raise ValueError(f"{qid}: expected a list in {key}")
    if not lead["evidence"]:
        raise ValueError(f"{qid}: missing evidence")
    locales = {}
    for row in lead["evidence"]:
        if not isinstance(row, dict) or row.get("wikidata_id") != qid:
            raise ValueError(f"{qid}: evidence belongs to a different author")
        for key in ("market", "locale", "source_url", "language_evidence"):
            if not isinstance(row.get(key), str) or not row[key].strip():
                raise ValueError(f"{qid}: missing evidence field {key}")
        if row.get("enrichment_status") not in ("checked", "not_selected"):
            raise ValueError(f"{qid}: incomplete enrichment snapshot")
        market = row["market"]
        if locales.setdefault(market, row["locale"]) != row["locale"]:
            raise ValueError(f"{qid}: conflicting locales for {market}")
    if set(lead["markets"]) != set(locales):
        raise ValueError(f"{qid}: markets and evidence disagree")
    return locales


def fingerprint(row):
    """Ignore JSON key order and workflow status. Keep original list order."""
    facts = {k: v for k, v in row.items() if k != "status"}
    text = json.dumps(facts, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def import_leads(session: Session, leads: list) -> dict:
    """Single-writer ORM upsert for a small batch, portable across SQL dialects."""
    if not isinstance(leads, list) or not leads:
        raise ValueError("Expected a non-empty list of cleaned leads")
    stats = Counter(authors_added=0, authors_updated=0, authors_unchanged=0,
                    markets_added=0, markets_updated=0, evidence_added=0, evidence_reused=0)
    seen = set()
    for lead in leads:
        locales = validate(lead)
        qid = lead["wikidata_id"]
        if qid in seen:
            raise ValueError(f"{qid}: duplicate lead in cleaned file")
        seen.add(qid)

        # Only the research fields belong to this import. Ignore incoming status.
        fields = {k: lead[k] for k in ("author_name", "name_variants", "review_reasons")}
        author = get_author(session, qid)
        if author is None:
            session.add(Author(wikidata_id=qid, status="found", **fields))
            stats["authors_added"] += 1
        else:
            # A missing label must not erase a previously known name.
            if fields["author_name"] is None and author.author_name:
                fields.pop("author_name")
            changes = {k: v for k, v in fields.items() if getattr(author, k) != v}
            for key, value in changes.items():
                setattr(author, key, value)
            stats["authors_updated" if changes else "authors_unchanged"] += 1
        session.flush()  # parent must exist before children, still reversible

        for market, locale in locales.items():
            membership = session.get(AuthorMarket, (qid, market))
            if membership is None:
                session.add(AuthorMarket(wikidata_id=qid, market=market, locale=locale))
                stats["markets_added"] += 1
            elif membership.locale != locale:
                membership.locale = locale
                stats["markets_updated"] += 1
        session.flush()

        # A changed observation creates history. Never rewrite older evidence.
        known = set(session.scalars(select(Evidence.fingerprint)
                                    .where(Evidence.wikidata_id == qid)))
        for row in lead["evidence"]:
            digest = fingerprint(row)
            if digest in known:
                stats["evidence_reused"] += 1
                continue
            session.add(Evidence(
                wikidata_id=qid, market=row["market"], source_url=row["source_url"],
                language_evidence=row["language_evidence"],
                enrichment_status=row["enrichment_status"],
                identity_match_status=row.get("identity_match_status"),
                fingerprint=digest, snapshot=row))
            known.add(digest)
            stats["evidence_added"] += 1
    session.flush()
    return dict(stats)
