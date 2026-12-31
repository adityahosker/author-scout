"""Author Scout 4B. The caller owns the transaction. No function here commits."""
from datetime import datetime, timezone
import hashlib
import json
import re
from collections import Counter

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Author, AuthorMarket, Draft, Evidence, EvidenceEvent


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
            for table in (Author, AuthorMarket, Evidence, Draft, EvidenceEvent)}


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


def validate(lead, market_locales=None):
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
        # The Wikidata client always emits this canonical URL. Fail closed.
        if row["source_url"] != f"https://www.wikidata.org/wiki/{qid}":
            raise ValueError(f"{qid}: source URL does not identify this Wikidata author")
        if row.get("reverse_wikidata_id") and row["reverse_wikidata_id"] != qid:
            if row.get("identity_match_status") != "conflicting_id":
                raise ValueError(f"{qid}: unexpected reverse Wikidata ID")
        market = row["market"]
        if market_locales is not None and market_locales.get(market) != row["locale"]:
            raise ValueError(f"{qid}: unknown market or locale mismatch")
        if locales.setdefault(market, row["locale"]) != row["locale"]:
            raise ValueError(f"{qid}: conflicting locales for {market}")
    if set(lead["markets"]) != set(locales):
        raise ValueError(f"{qid}: markets and evidence disagree")
    return locales


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=False)


def fingerprint(row):
    """Only normalise known unordered collections. Never mutate the snapshot."""
    facts = {k: v for k, v in row.items() if k != "status"}
    if "works" in facts:
        books = []
        for work in facts["works"]:
            book = dict(work)
            if isinstance(book.get("subjects"), list):
                book["subjects"] = sorted(book["subjects"], key=canonical)
            books.append(book)
        facts["works"] = sorted(books, key=canonical)
    if isinstance(facts.get("open_library_ids"), list):
        facts["open_library_ids"] = sorted(facts["open_library_ids"])
    return hashlib.sha256(canonical(facts).encode("utf-8")).hexdigest()


def current_evidence(session, qid, market):
    """Latest imported state, even when it refers back to an older snapshot."""
    return session.scalar(
        select(Evidence).join(EvidenceEvent, EvidenceEvent.evidence_id == Evidence.id)
        .where(Evidence.wikidata_id == qid, Evidence.market == market)
        .order_by(EvidenceEvent.id.desc()).limit(1)
    )


def import_leads(session: Session, leads: list, market_locales=None) -> dict:
    """Single-writer ORM upsert for a small batch, portable across SQL dialects."""
    if not isinstance(leads, list) or not leads:
        raise ValueError("Expected a non-empty list of cleaned leads")
    stats = Counter(authors_added=0, authors_updated=0, authors_unchanged=0,
                    markets_added=0, markets_updated=0, evidence_added=0, evidence_reused=0, events_added=0)
    seen = set()
    for lead in leads:
        locales = validate(lead, market_locales)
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

        # Step 4B used order-sensitive digests. Recompute keys from the original
        # snapshots in memory, preserving every legacy ID, fingerprint and byte.
        previous = session.scalars(select(Evidence).where(
            Evidence.wikidata_id == qid).order_by(Evidence.id))
        known = {}
        for item in previous:
            known.setdefault(fingerprint(item.snapshot), item)

        # One input batch has no observation order within a market. Reject
        # conflicting snapshots instead of silently picking a winner.
        batch = {}
        for row in lead["evidence"]:
            digest = fingerprint(row)
            market = row["market"]
            if batch.setdefault(market, digest) != digest:
                raise ValueError(f"{qid}: competing evidence for {market} in one import")
            if digest in known:
                item = known[digest]
                stats["evidence_reused"] += 1
            else:
                item = Evidence(
                    wikidata_id=qid, market=market, source_url=row["source_url"],
                    language_evidence=row["language_evidence"],
                    enrichment_status=row["enrichment_status"],
                    identity_match_status=row.get("identity_match_status"),
                    fingerprint=digest, snapshot=row)
                session.add(item)
                session.flush()
                known[digest] = item
                stats["evidence_added"] += 1

            current = current_evidence(session, qid, market)
            if current is None or current.id != item.id:
                session.add(EvidenceEvent(evidence_id=item.id,
                            imported_at_utc=datetime.now(timezone.utc).isoformat()))
                session.flush()
                stats["events_added"] += 1
    return dict(stats)
