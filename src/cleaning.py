"""Step 3: one lead per Wikidata ID, with original evidence kept per market."""
import html
import json
import unicodedata
from pathlib import Path

import pandas as pd
import yaml


def clean_text(value):
    """Decode HTML and standardise whitespace while preserving accents."""
    if not isinstance(value, str):
        return None
    text = unicodedata.normalize("NFC", html.unescape(value))
    return " ".join(text.split()) or None


def count_values(series):
    # Convert Pandas counters to ordinary Python integers for JSON.
    return {str(k): int(v) for k, v in series.value_counts().items()}


def build_leads(rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError("Expected a non-empty list of enriched author records.")

    # Flatten nested metrics for analysis. Leave books and candidate lists intact.
    frame = pd.json_normalize(rows, sep=".")
    required = ["wikidata_id", "market", "language_evidence", "enrichment_status",
                "source_url", "status"]
    for column in required:
        if column not in frame or not frame[column].map(clean_text).notna().all():
            raise ValueError(f"Missing required field: {column}")
    if not frame["wikidata_id"].str.fullmatch(r"Q[1-9][0-9]*", na=False).all():
        raise ValueError("Invalid Wikidata ID. Inspect the input before merging.")
    if not frame["enrichment_status"].isin(["checked", "not_selected"]).all():
        raise ValueError("Use a completed enrichment snapshot, not a partial run.")

    # An author can appear in several markets. Retain every distinct source row.
    # Comparing sorted JSON also handles dictionaries and lists in the source.
    frame["signature"] = [json.dumps(r, sort_keys=True) for r in rows]
    distinct = frame.drop_duplicates(subset=["signature"]).copy()
    distinct["name"] = [clean_text(rows[i].get("author_name")) for i in distinct.index]
    placeholder = distinct["name"].str.fullmatch(r"Q[0-9]+", na=False)
    distinct.loc[placeholder, "name"] = None

    # Flag shared names and shared catalogue IDs. Neither is a safe merge key.
    owners = {}
    for i, row in distinct.iterrows():
        keys = []
        if row["name"]:
            keys.append(("name", row["name"].casefold()))
        source = rows[i]
        ids = list(source.get("open_library_ids") or [])
        ids.append(source.get("verified_open_library_id"))
        keys.extend(("open_library_id", key) for key in ids if key)
        for key in keys:
            owners.setdefault(key, set()).add(row["wikidata_id"])

    flags = {}
    for (kind, _), qids in owners.items():
        if len(qids) > 1:
            for qid in qids:
                flags.setdefault(qid, set()).add("shared_" + kind)

    leads = []
    for qid, group in distinct.groupby("wikidata_id", sort=True):
        names = list(dict.fromkeys(group["name"].dropna()))
        reasons = set(flags.get(qid, set()))
        if not names:
            reasons.add("missing_name")
        if len({name.casefold() for name in names}) > 1:
            reasons.add("name_variants")
        if group["market"].duplicated().any():
            reasons.add("different_records_same_market")
        if group["status"].nunique() > 1:
            reasons.add("status_conflict")

        # Keep every source URL, book, candidate and market-specific language flag.
        # A search candidate is never promoted to a verified work here.
        evidence = [rows[i] for i in group.index]
        for record in evidence:
            if record.get("identity_match_status") in (
                "ambiguous", "conflicting_id", "candidate_match", "direct_id_only"
            ):
                reasons.add(record["identity_match_status"])
        leads.append({
            "wikidata_id": qid,
            "author_name": names[0] if names else None,
            "name_variants": names,
            "markets": sorted(group["market"].unique().tolist()),
            "status": group["status"].iloc[0] if group["status"].nunique() == 1 else None,
            "review_reasons": sorted(reasons),
            "evidence": evidence,
        })

    # Missing ratings and genuine zero ratings have different meanings.
    ratings = distinct.get("engagement.ratings_count",
                           pd.Series(index=distinct.index, dtype="Float64"))
    verified = distinct.get("identity_match_status", pd.Series(index=distinct.index, dtype="object"))
    quality = {
        "input_rows": len(rows),
        "exact_duplicates_removed": len(frame) - len(distinct),
        "distinct_evidence_rows": len(distinct),
        "unique_leads": len(leads),
        "multi_market_leads": sum(len(a["markets"]) > 1 for a in leads),
        "leads_flagged_for_review": sum(bool(a["review_reasons"]) for a in leads),
        "missing_lead_names": sum(a["author_name"] is None for a in leads),
        "market_rows": count_values(distinct["market"]),
        "language_evidence_rows": count_values(distinct["language_evidence"]),
        "enrichment_rows": count_values(distinct["enrichment_status"]),
        "verified_identity_rows": int(verified.eq("verified_cross_id").sum()),
        "rating_count_present_rows": int(ratings.notna().sum()),
        "rating_count_missing_rows": int(ratings.isna().sum()),
        "zero_rating_count_rows": int(ratings.eq(0).sum()),
    }
    return leads, quality


def run_cleaning(folder):
    source = folder / "authors_enriched.json"
    rows = json.loads(source.read_text(encoding="utf-8-sig"))
    leads, quality = build_leads(rows)
    for filename, data in [("authors_clean.json", leads), ("quality_report.json", quality)]:
        path = folder / filename
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False),
                        encoding="utf-8")
        temp.replace(path)
    print("Step 3 | Data quality")
    print(json.dumps(quality, indent=2, ensure_ascii=False))
    return leads


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    config = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8-sig"))
    run_cleaning(root / config["paths"]["processed"])
