"""Research queue for the current pipeline. Never reads review data."""
import argparse
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func, select

from src.baseline import assess
from src.database.connection import ROOT, build_engine, session_factory
from src.database.rankings import ActiveRanking, RankedLead, publish, queue
from src.database.repositories import fingerprint, import_leads, validate
from src.dev_score import key_for_tie, scores
from src.labeling import digest, write
from src.wikidata import fetch_wikidata
from src.work_evidence import FIELDS, LANG, describe, entity

VERSION = "enriched-v1"


def query(ids):
    # Caller supplies validated production IDs. Never attach a development split.
    import re
    if not ids or any(not re.fullmatch(r"Q[1-9][0-9]*", q) for q in ids):
        raise ValueError("Invalid production batch")
    values = " ".join("wd:" + q for q in sorted(ids))
    return f"""SELECT DISTINCT ?author ?work ?route ?kind ?genre ?trait ?language WHERE {{
      {{ VALUES ?author {{ {values} }}
         ?work wdt:P50 ?author . BIND("P50" AS ?route) }}
      UNION
      {{ VALUES ?author {{ {values} }}
         ?author wdt:P800 ?work . BIND("P800" AS ?route) }}
      FILTER(isIRI(?work))
      OPTIONAL {{ ?work wdt:P31 ?kind . FILTER(isIRI(?kind)) }}
      OPTIONAL {{ ?work wdt:P136 ?genre . FILTER(isIRI(?genre)) }}
      OPTIONAL {{ ?work wdt:P1552 ?trait . FILTER(isIRI(?trait)) }}
      OPTIONAL {{ ?work wdt:P407 ?language . FILTER(isIRI(?language)) }}
    }}"""


def collect(ids, data):
    groups = {q: {} for q in ids}
    rows = data["results"]["bindings"]
    if not isinstance(rows, list):
        raise ValueError("Malformed work result")
    for row in rows:
        q, work = entity(row["author"]), entity(row["work"])
        route = row["route"]["value"]
        if q not in groups or route not in ("P50", "P800"):
            raise ValueError("Unrelated author or invalid relationship")
        record = groups[q].setdefault(work, {k: set() for k in (*FIELDS, "route")})
        record["route"].add(route)
        for field in FIELDS:
            if field in row:
                record[field].add(entity(row[field]))
    return groups


def market_score(q, row, records):
    checked = assess(q, row)
    counts, sources = describe(q, records, row["locale"])
    links = {"writing" if checked["language_points"] else "unknown": [checked["source_url"]]}
    if checked["title_evidence"]:
        links["catalogue"] = [checked["title_evidence"]["source_url"]]
    for source in sources:
        kind = source["category"]
        if kind in ("novel_signal", "literary_only"):
            key = "novel" if kind == "novel_signal" else "literary"
            links.setdefault(key, []).append(source["work_url"])
            if key == "novel" and LANG[row["locale"]] in source["language"]:
                links.setdefault("listed", []).append(source["work_url"])
    old, score = scores({"links": links})
    reasons = ["Writing language recorded" if "writing" in links else "Writing language unverified"]
    descriptions = {"catalogue": "linked catalogue title", "novel": "credited novel signal",
                    "listed": "target language listed on a novel", "literary": "literary work signal"}
    reasons.extend(text for key, text in descriptions.items() if key in links)
    return dict(market=row["market"], locale=row["locale"], score=score, baseline=old,
                reason=", ".join(reasons) + ".", links=links, counts=counts,
                input_id=fingerprint(row), work_sources=sources)


def rank(leads, config, fetch=fetch_wikidata):
    size = config["ranking"]["batch_size"]
    if type(size) is not int or not 1 <= size <= 10:
        raise ValueError("Expected ranking.batch_size between 1 and 10")
    locales = {m["country"]: m["locale"] for m in config["markets"].values()}
    by_id = {}
    for lead in leads:
        validate(lead, locales)
        q = lead["wikidata_id"]
        if q in by_id:
            raise ValueError("Duplicate cleaned author")
        by_id[q] = lead
    if not by_id:
        raise ValueError("Empty lead batch")
    ids, result = sorted(by_id), []
    for start in range(0, len(ids), size):
        batch = ids[start:start+size]
        groups = collect(batch, fetch(query(batch), config))
        for q in batch:
            choices = {}
            for e in by_id[q]["evidence"]:
                item = market_score(q, e, groups[q])
                if choices.setdefault(e["market"], item) != item:
                    raise ValueError("Conflicting market evidence")
            best = min(choices.values(), key=lambda r: (-r["score"], r["market"]))
            result.append(dict(wikidata_id=q, markets=choices, **{
                k: best[k] for k in ("score", "market", "locale", "links", "reason")}))
        print(f"Ranked {len(result)}/{len(ids)}", flush=True)
    result.sort(key=lambda r: (-r["score"], key_for_tie(r["wikidata_id"])))
    for position, row in enumerate(result, 1):
        row["position"] = position
    return result


def commit_batch(engine, leads, config, rows):
    locales = {m["country"]: m["locale"] for m in config["markets"].values()}
    if {a["wikidata_id"] for a in leads} != {a["wikidata_id"] for a in rows} or len(rows) != len(leads):
        raise ValueError("Ranking does not cover this batch")
    # Add only the two new tables. Existing tables and human decisions stay intact.
    RankedLead.__table__.create(engine, checkfirst=True)
    ActiveRanking.__table__.create(engine, checkfirst=True)
    snapshot = digest([VERSION, rows])
    with session_factory(engine).begin() as session:
        stats = import_leads(session, leads, market_locales=locales)
        state = publish(session, snapshot, VERSION, rows)
        current = queue(session)
        if any("stale_evidence" in r["review_flags"] for r in current):
            raise ValueError("Rankings refer to different input evidence")
    print("COMMITTED", VERSION, snapshot[:12], state, stats)
    return stats


def export(engine, folder):
    with session_factory(engine)() as session:
        active = session.get(ActiveRanking, 1)
        rows = queue(session)
        total = session.scalar(select(func.count()).select_from(RankedLead))
        snapshot = active.snapshot
        version = session.scalar(select(RankedLead.version).where(RankedLead.snapshot == snapshot).limit(1))
    path = folder / "research_queue.json"
    write(path, dict(snapshot=snapshot, version=version, rows=rows))
    print("Active snapshot:", snapshot[:12], "authors:", len(rows), "historical + current rows:", total)
    print("Score distribution:", dict(sorted(Counter(r["score"] for r in rows).items())))
    print("Review flags (may overlap):", dict(Counter(x for r in rows for x in r["review_flags"])))
    print("Queue:", path)


def persist_ranked(leads, config, folder):
    rows = rank(leads, config)
    engine = build_engine()
    try:
        stats = commit_batch(engine, leads, config, rows)
        export(engine, folder)
        return stats
    finally:
        engine.dispose()


def backup(engine):
    if engine.dialect.name != "sqlite" or not Path(engine.url.database).is_file():
        raise ValueError("Expected existing SQLite file")
    dest = ROOT / "data/backups" / ("before_6g_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f.db"))
    dest.parent.mkdir(parents=True, exist_ok=True)
    with engine.connect() as conn, closing(sqlite3.connect(dest)) as copy:
        conn.connection.driver_connection.backup(copy)
        if copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or copy.execute("PRAGMA foreign_key_check").fetchall():
            raise ValueError("Backup verification failed")
        print("Verified backup:", dest, "authors:", copy.execute("SELECT count(*) FROM authors").fetchone()[0])


if __name__ == "__main__":
    import yaml
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["backup", "export"])
    args = parser.parse_args()
    engine = build_engine()
    try:
        if args.action == "backup":
            backup(engine)
        else:
            cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8-sig"))
            export(engine, ROOT / cfg["paths"]["processed"])
    finally:
        engine.dispose()
