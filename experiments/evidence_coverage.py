import json
from collections import Counter
from pathlib import Path
import yaml

root = Path(__file__).resolve().parents[1]
config = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8-sig"))
path = root / config["paths"]["processed"] / "authors_clean.json"
leads = json.loads(path.read_text(encoding="utf-8-sig"))
rows = [r for lead in leads for r in lead["evidence"]]
if not rows or len({(r["wikidata_id"], r["market"]) for r in rows}) != len(rows):
    raise ValueError("Expected one current record per author and market")

def report(label, group):
    checked = [r for r in group if r["enrichment_status"] == "checked"]
    verified = [r for r in checked if r.get("identity_match_status") == "verified_cross_id"]
    counts = [(r.get("engagement") or {}).get("ratings_count") for r in verified]
    known = sum(type(n) is int and n >= 0 for n in counts)
    books = sum(any(w.get("title") and w.get("source_url") for w in r.get("works", []))
                for r in verified)
    print(f"{label}: total={len(group)}, checked={len(checked)}, verified={len(verified)}, "
          f"with_title_link={books}, ratings_known={known}, zeros={counts.count(0)}")
    print("  Matches:", dict(Counter(r["identity_match_status"] for r in checked)))

for market in sorted({r["market"] for r in rows}):
    report(market, [r for r in rows if r["market"] == market])
report("All markets", rows)
for n in (0, 1):
    report(f"Starting with {n} Open Library IDs",
           [r for r in rows if len(r.get("open_library_ids") or []) == n])
