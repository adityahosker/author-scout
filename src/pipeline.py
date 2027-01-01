"""Author Scout, Step 2C.3. Run from the project root: python src/pipeline.py"""
import hashlib
import json
import logging
import time
from collections import Counter
from pathlib import Path

import requests
import yaml
from dotenv import load_dotenv
from sqlalchemy.exc import SQLAlchemyError

import openlibrary as ol
from wikidata import discover_authors
from cleaning import run_cleaning
from baseline import publish as publish_baseline
from database.import_leads import persist_leads

ROOT = Path(__file__).resolve().parent.parent


def discover(config, folder):
    """Publish the discovery snapshot only after every market succeeds."""
    rows = []
    for key in config["markets"]:
        group = discover_authors(key, config)
        if not group:
            raise ValueError(f"No discovery records for {key}. Check the query.")
        rows.extend(group)

    # An author can belong to multiple markets. Preserve both market records.
    keys = {(a["market"], a["wikidata_id"]) for a in rows}
    if len(keys) != len(rows):
        raise ValueError("Duplicate author within a market. Check discovery.")
    ol.save_json(folder / "discovered_authors.json", rows)
    print(f"Discovery: {len(rows)} records | {len({a['wikidata_id'] for a in rows})} unique IDs")
    return rows


def choose(rows, config):
    """Pick the same linked/unlinked pair as the pilot, then alternate by ID status."""
    limit = config["enrichment"]["per_market"]
    if type(limit) is not int or limit < 0:
        raise ValueError("enrichment.per_market must be a non-negative integer")
    chosen = set()
    for market in config["markets"].values():
        country = market["country"]
        pools = []
        for count, preferred in [(1, "Q3118678"), (0, "Q110397426")]:
            ids = [a["wikidata_id"] for a in rows if a["market"] == country
                   and len(a["open_library_ids"]) == count]
            pools.append(sorted(ids, key=lambda q: (q != preferred, q)))
        # Multiple existing IDs need human review before automatic lookup.
        ordered = []
        for i in range(max(map(len, pools))):
            ordered.extend(pool[i] for pool in pools if i < len(pool))
        chosen.update((country, q) for q in ordered[:limit])
    return chosen


def checkpoint(author, config):
    """A changed discovery record or endpoint must not reuse an old match."""
    signature = ["ol-match-v1", config["api"]["openlibrary_base_url"], author]
    key = hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()
    return ROOT / config["paths"]["cache"] / "matches" / f"{key}.json"


def resume(path, config, author):
    policy = config["cache"]
    if not policy["enabled"] or not path.exists():
        return None
    if time.time() - path.stat().st_mtime >= policy["expiry_hours"] * 3600:
        return None
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        # Reject misplaced or partially written checkpoints before reusing them.
        if not isinstance(saved, dict) or saved.get("enrichment_status") != "checked":
            return None
        if not all(k in saved and saved[k] == v for k, v in author.items()):
            return None
        status = saved.get("identity_match_status")
        if status not in ("verified_cross_id", "direct_id_only", "candidate_match",
                          "ambiguous", "conflicting_id", "unmatched"):
            return None
        if status == "verified_cross_id":
            if saved.get("reverse_wikidata_id") != author["wikidata_id"]:
                return None
        elif saved.get("works") or saved.get("engagement") is not None:
            return None
        return saved
    except ValueError:
        logging.warning("Invalid checkpoint. Rebuilding.")
    return None


def enrich(rows, config):
    selected = choose(rows, config)
    print(f"Selected for enrichment: {len(selected)}")
    client = None
    output = []
    reused = 0
    stopped = False
    try:
        for author in rows:
            key = author["market"], author["wikidata_id"]
            # A missing count stays unknown. Discovery and identity are separate.
            row = {**author, "enrichment_status": "not_selected",
                   "identity_match_status": None, "works": [],
                   "catalogued_work_count": None, "engagement": None}
            if key in selected:
                path = checkpoint(author, config)
                saved = resume(path, config, author)
                if saved is not None:
                    row = saved
                    reused += 1
                elif stopped:
                    row["enrichment_status"] = "deferred"
                else:
                    try:
                        if client is None:
                            client = ol.Client(config)
                        row = ol.enrich_author(author, client)
                    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as err:
                        response = getattr(err, "response", None)
                        code = getattr(response, "status_code", None)
                        row["enrichment_status"] = "error"
                        row["error_type"] = type(err).__name__
                        row["http_status"] = code
                        print(f"Lookup failed for {key}: {type(err).__name__} HTTP={code}")
                        if code == 429:
                            print("Retry-After:", response.headers.get("Retry-After", "unspecified"))
                        # Stop requesting on service errors. Still load valid checkpoints.
                        stopped = code != 404
                    else:
                        row["enrichment_status"] = "checked"
                        if config["cache"]["enabled"]:
                            ol.save_json(path, row)
            output.append(row)
    finally:
        if client is not None:
            client.session.close()
    print(f"Checkpoints reused={reused} | Open Library network lookups={client.fetches if client else 0}"
          f" | Open Library HTTP cache hits={client.hits if client else 0}")
    return output


def report(rows, config):
    for market in config["markets"].values():
        name = market["country"]
        group = [r for r in rows if r["market"] == name]
        states = Counter(r["enrichment_status"] for r in group)
        matches = Counter(r["identity_match_status"] for r in group
                          if r["enrichment_status"] == "checked")
        print(f"{name} ({len(group)}) | {dict(states)} | {dict(matches)}")
    ratings = sum((r.get("engagement") or {}).get("ratings_count") is not None for r in rows)
    print(f"Rows with a recorded rating count: {ratings}/{len(rows)}")


def main():
    start = time.perf_counter()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(message)s")
    load_dotenv(ROOT / ".env")
    config = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8-sig"))
    for key in ("raw", "processed", "cache"):
        (ROOT / config["paths"][key]).mkdir(parents=True, exist_ok=True)
    folder = ROOT / config["paths"]["processed"]
    rows = discover(config, folder)
    combined = enrich(rows, config)
    report(combined, config)
    partial = any(r["enrichment_status"] in ("error", "deferred") for r in combined)
    destination = folder / ("authors_partial.json" if partial else "authors_enriched.json")
    ol.save_json(destination, combined)
    print(f"Saved {len(combined)} rows to {destination} in {time.perf_counter()-start:.2f}s")
    if partial:
        raise SystemExit("Partial run. Last successful combined file preserved. Resolve the error and rerun.")
    
    print("\n" + "=" * 60)
    print("STARTING DATA CLEANING")
    print("=" * 60)

    leads = run_cleaning(folder)

    print("STARTING DATABASE IMPORT")
    if "ranking" in config:
        # Direct script execution puts src/ on sys.path. Add its parent for package imports.
        import sys
        project = str(Path(__file__).resolve().parents[1])
        if project not in sys.path:
            sys.path.insert(0, project)
        from src.production_rank import persist_ranked
        stats = persist_ranked(leads, config, folder)
    else:
        stats = persist_leads(leads, config)
    publish_baseline(leads, folder)
    print(f"Pipeline completed in {time.perf_counter()-start:.2f}s")
    return stats


if __name__ == "__main__":
    try:
        main()
    except SQLAlchemyError as exc:
        raise SystemExit(f"Database error: {type(exc).__name__}. Check schema and access.") from None
