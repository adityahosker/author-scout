"""Offline review-priority benchmarks. No outreach, database writes or network access."""
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

VERSION = "review-v1"


def assess(qid, row):
    """Keep every signal attached to the same author and market."""
    url = f"https://www.wikidata.org/wiki/{qid}"
    if row["wikidata_id"] != qid or row["source_url"] != url:
        raise ValueError("Mismatched Wikidata record")
    if row["enrichment_status"] not in ("checked", "not_selected"):
        raise ValueError("Incomplete enrichment")
    if row["language_evidence"] not in ("writing_confirmed", "needs_verification"):
        raise ValueError("Unknown language evidence")
    confirmed = row["language_evidence"] == "writing_confirmed"
    verified = (row["enrichment_status"] == "checked"
                and row.get("identity_match_status") == "verified_cross_id"
                and row.get("reverse_wikidata_id") == qid)
    book = None
    ratings = None
    if verified:
        for work in row.get("works", []):
            title = work.get("title")
            link = work.get("source_url") or ""
            if (isinstance(title, str) and title.strip()
                    and re.fullmatch(r"https://openlibrary.org/works/OL[0-9]+W", link)):
                book = {"title": title.strip(), "source_url": link}
                break
        n = (row.get("engagement") or {}).get("ratings_count")
        if type(n) is int and n >= 0:
            ratings = n
    reason = ("Target writing language recorded" if confirmed
              else "Target writing language needs verification")
    reason += ". " + ("Linked catalogue title available." if book
                      else "No verified title in this snapshot.")
    return dict(market=row["market"], locale=row["locale"], source_url=url,
                language_points=int(confirmed), title_points=int(book is not None),
                identity=row.get("identity_match_status") or row["enrichment_status"],
                cross_verified=verified, title_evidence=book, ratings_count=ratings,
                ratings_source=row.get("search_url") if ratings is not None else None,
                reason=reason)


def build_report(leads):
    if not isinstance(leads, list) or not leads:
        raise ValueError("Empty or invalid cleaned snapshot")
    records = {}
    for lead in leads:
        qid = lead["wikidata_id"]
        if not re.fullmatch(r"Q[1-9][0-9]*", qid) or qid in records:
            raise ValueError("Invalid or repeated author ID")
        evidence = sorted((assess(qid, r) for r in lead["evidence"]), key=lambda x: x["market"])
        if not evidence or len({r["market"] for r in evidence}) != len(evidence):
            raise ValueError("Missing or repeated market evidence")
        flags = set(lead["review_reasons"])
        if not lead.get("author_name"):
            flags.add("missing_name")
        records[qid] = dict(wikidata_id=qid, review_reasons=sorted(flags), evidence=evidence)
    # Stable pseudo-random order within ties. Never prefer low IDs or input order.
    tie = {q: hashlib.sha256(f"{VERSION}|{q}".encode()).hexdigest() for q in records}
    report = dict(version=VERSION, authors=records, rankings={}, summary={})
    for rule in ("language", "language_plus_title"):
        ranking = []
        for qid, author in records.items():
            def points(r):
                return r["language_points"] + (r["title_points"] if rule == "language_plus_title" else 0)
            best = max(author["evidence"], key=points)
            ranking.append(dict(wikidata_id=qid, score=points(best), market=best["market"],
                                reason=best["reason"] if rule == "language_plus_title"
                                else best["reason"].split(".")[0] + "."))
        ranking.sort(key=lambda r: (-r["score"], tie[r["wikidata_id"]]))
        report["rankings"][rule] = ranking
        top = ranking[:10]
        cutoff = top[-1]["score"]
        report["summary"][rule] = dict(
            score_counts=dict(Counter(r["score"] for r in ranking)),
            cutoff_score=cutoff, tied_at_cutoff=sum(r["score"] == cutoff for r in ranking),
            top10_markets=dict(Counter(r["market"] for r in top)))
    a, b = report["rankings"].values()
    report["summary"]["top10_overlap"] = len(
        {r["wikidata_id"] for r in a[:10]} & {r["wikidata_id"] for r in b[:10]})
    return report


def publish(leads, folder):
    report = build_report(leads)
    path = folder / "baseline.json"
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True,
                               allow_nan=False), encoding="utf-8")
    temp.replace(path)
    print("Baseline authors:", len(report["authors"]))
    print(json.dumps(report["summary"], indent=2))
    return report


if __name__ == "__main__":
    import yaml
    root = Path(__file__).resolve().parents[1]
    config = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8-sig"))
    folder = root / config["paths"]["processed"]
    publish(json.loads((folder / "authors_clean.json").read_text(encoding="utf-8-sig")), folder)
