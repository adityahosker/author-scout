"""Step 6C.1. Measure additional work evidence on the frozen dev set."""
from collections import Counter

import yaml

from src.novel_evidence import (BASE, LANG, LOCALES, ROOT, distinct, entity,
                                packet, read, validate, workspace, write)

FIELDS = ("kind", "genre", "trait", "language")
NOVEL = {"Q8261", "Q5248657"}  # novel, debut novel
LITERARY = "Q7725634"
CONTROL = ("Q15449810", "Q55643023")


def query(cards):
    ids = " ".join("wd:" + q for q in validate(cards))
    # Each branch is restricted to our authors before looking up metadata.
    return f"""SELECT DISTINCT ?author ?work ?route ?kind ?genre ?trait ?language WHERE {{
      {{ VALUES ?author {{ {ids} }}
         ?work wdt:P50 ?author . BIND("P50" AS ?route) }}
      UNION
      {{ VALUES ?author {{ {ids} }}
         ?author wdt:P800 ?work . BIND("P800" AS ?route) }}
      FILTER(isIRI(?work))
      OPTIONAL {{ ?work wdt:P31 ?kind . FILTER(isIRI(?kind)) }}
      OPTIONAL {{ ?work wdt:P136 ?genre . FILTER(isIRI(?genre)) }}
      OPTIONAL {{ ?work wdt:P1552 ?trait . FILTER(isIRI(?trait)) }}
      OPTIONAL {{ ?work wdt:P407 ?language . FILTER(isIRI(?language)) }}
    }}"""


def collect(cards, response):
    groups = {qid: {} for qid in validate(cards)}
    rows = response["results"]["bindings"]
    if not isinstance(rows, list):
        raise ValueError("Malformed result")
    for row in rows:
        author, work = entity(row["author"]), entity(row["work"])
        route = row["route"]["value"]
        if author not in groups or route not in ("P50", "P800"):
            raise ValueError("Unexpected author or link")
        record = groups[author].setdefault(work, {k: set() for k in (*FIELDS, "route")})
        record["route"].add(route)
        for key in FIELDS:
            if key in row:
                record[key].add(entity(row[key]))
    return groups


def classify(record):
    if "P50" not in record["route"]:
        return "notable_only"
    if NOVEL & (record["kind"] | record["genre"] | record["trait"]):
        return "novel_signal"
    if LITERARY in record["kind"]:
        return "literary_only"
    return "other"


def describe(qid, works, locale):
    sources = []
    counts = dict(novel_signal=0, literary_only=0, target_language_novels=0)
    for work, record in sorted(works.items()):
        category = classify(record)
        source = {k: sorted(v) for k, v in record.items()}
        source.update(work_url=BASE + work, author_url=BASE + qid, category=category)
        sources.append(source)
        if category in ("novel_signal", "literary_only"):
            counts[category] += 1
        if category == "novel_signal" and LANG[locale] in record["language"]:
            counts["target_language_novels"] += 1
    return counts, sources


def run(folder, cards, fetch):
    validate(cards)
    if Counter(c["market"] for c in cards) != {m: 7 for m in LOCALES}:
        raise ValueError("Expected seven development authors per market")
    leads = {r["wikidata_id"]: r for r in read(folder / "frozen_inputs.json")}
    original = {c["wikidata_id"]: packet(c, leads[c["wikidata_id"]])[0] for c in cards}
    output, enriched = {}, []
    for market, locale in LOCALES.items():
        batch = [c for c in cards if c["market"] == market]
        groups = collect(batch, fetch(query(batch)))
        before, after = [], []
        for qid, works in groups.items():
            counts, sources = describe(qid, works, locale)
            output[qid] = dict(counts=counts, sources=sources)
            before.append(original[qid])
            after.append({**original[qid], **counts})
        enriched.extend(after)
        print(market, "any_link=", sum(bool(v) for v in groups.values()),
              "literary_only_present=", sum(r["literary_only"] > 0 for r in after),
              "novel_signal=", sum(r["novel_signal"] > 0 for r in after),
              "two_plus=", sum(r["novel_signal"] >= 2 for r in after),
              "target_language=", sum(r["target_language_novels"] > 0 for r in after),
              "distinct=", distinct(before), "->", distinct(after))
    print("Distinct inputs:", distinct(original.values()), "->", distinct(enriched))
    author, work = CONTROL
    if author in output:
        match = next((s for s in output[author]["sources"] if s["work_url"] == BASE + work), None)
        print("Control:", match)
        if (not match or match["category"] != "novel_signal"
                or "Q1321" not in match["language"]):
            raise ValueError("Live control failed. Check source and query before proceeding.")
    else:
        print("Control author absent from this development sample.")
    path = folder / "works_dev_v2.json"
    write(path, output)
    print("Saved", len(output), "development records to", path)


def main():
    from dotenv import load_dotenv
    from src.wikidata import fetch_wikidata

    load_dotenv(ROOT / ".env")
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8-sig"))
    folder, cards = workspace()
    run(folder, cards, lambda sparql: fetch_wikidata(sparql, cfg))


if __name__ == "__main__":
    main()
