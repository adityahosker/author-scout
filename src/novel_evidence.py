"""Step 6C. Measure exact novel links for development authors only."""
import json
import re
from collections import Counter

import yaml

from src.evidence_audit import packet
from src.labeling import ROOT, read, write
from src.review_store import workspace

LOCALES = {"France": "fr-FR", "Germany": "de-DE", "Mexico": "es-MX"}
LANG = {"fr-FR": "Q150", "de-DE": "Q188", "es-MX": "Q1321"}
BASE = "https://www.wikidata.org/wiki/"


def validate(cards):
    ids = [c["wikidata_id"] for c in cards]
    if (len(set(ids)) != len(ids) or not ids or
            any(not re.fullmatch(r"Q[1-9][0-9]*", q) for q in ids)):
        raise ValueError("Missing, duplicate or unsafe author ID")
    for c in cards:
        if c["split"] != "dev" or LOCALES.get(c["market"]) != c["locale"]:
            raise ValueError("Expected development cards with matching locales")
    return sorted(ids)


def query(cards):
    values = " ".join("wd:" + q for q in validate(cards))
    return f"""SELECT DISTINCT ?author ?work ?language WHERE {{
      VALUES ?author {{ {values} }}
      ?work wdt:P50 ?author ;
            wdt:P31 wd:Q8261 .
      OPTIONAL {{ ?work wdt:P407 ?language . }}
    }}"""


def entity(binding):
    if binding.get("type") != "uri":
        raise ValueError("Expected entity URI")
    match = re.fullmatch(r"https?://www\.wikidata\.org/entity/(Q[1-9][0-9]*)",
                         binding["value"])
    if not match:
        raise ValueError("Invalid Wikidata URI")
    return match.group(1)


def collect(cards, response):
    # Group by work ID, since multiple language statements can repeat a row.
    groups = {q: {} for q in validate(cards)}
    rows = response["results"]["bindings"]
    if not isinstance(rows, list):
        raise ValueError("Invalid SPARQL bindings")
    for row in rows:
        author = entity(row["author"])
        work = entity(row["work"])
        if author not in groups:
            raise ValueError("Unexpected author in response")
        languages = groups[author].setdefault(work, set())
        if "language" in row:
            languages.add(entity(row["language"]))
    return groups


def combine(facts, works):
    target = LANG[facts["target_locale"]]
    sources = []
    for work, languages in sorted(works.items()):
        sources.append({"url": BASE + work, "languages": sorted(languages)})
    # No IDs, names, labels, or URLs in the fields used to compare inputs.
    extra = {"linked_novels": len(works),
             "listing_target_language": sum(target in langs for langs in works.values())}
    return {**facts, **extra}, sources


def distinct(rows):
    return len({json.dumps(row, sort_keys=True) for row in rows})


def run(folder, cards, fetch):
    validate(cards)
    if Counter(c["market"] for c in cards) != {m: 7 for m in LOCALES}:
        raise ValueError("Expected seven development authors per market")
    leads = {r["wikidata_id"]: r for r in read(folder / "frozen_inputs.json")}
    original = {c["wikidata_id"]: packet(c, leads[c["wikidata_id"]])[0] for c in cards}
    result = {}
    for market in LOCALES:
        batch = [c for c in cards if c["market"] == market]
        groups = collect(batch, fetch(query(batch)))
        before, after = [], []
        for qid, works in groups.items():
            facts, sources = combine(original[qid], works)
            result[qid] = {"novels": sources}
            before.append(original[qid])
            after.append(facts)
        print(market, "authors=", len(batch),
              "with_novel=", sum(x["linked_novels"] > 0 for x in after),
              "with_two_plus=", sum(x["linked_novels"] >= 2 for x in after),
              "with_target_language=", sum(x["listing_target_language"] > 0 for x in after),
              "distinct_inputs=", distinct(before), "->", distinct(after))
    path = folder / "novels_dev_v1.json"
    write(path, result)  # Only publish after all three batches pass validation.
    print("Saved", len(result), "development records to", path)


def main():
    from dotenv import load_dotenv
    from src.wikidata import fetch_wikidata

    load_dotenv(ROOT / ".env")
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8-sig"))
    folder, cards = workspace()
    run(folder, cards, lambda sparql: fetch_wikidata(sparql, cfg))


if __name__ == "__main__":
    main()
