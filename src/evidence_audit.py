"""Offline Step 6A. Run python -m src.evidence_audit from the project root."""
import json
from collections import Counter
from src.baseline import assess
from src.labeling import read
from src.review_store import workspace


def packet(card, lead):
    """Separate prompt facts from the local citation lookup. Never serialize a whole lead."""
    qid = card["wikidata_id"]
    if card["split"] != "dev" or lead["wikidata_id"] != qid:
        raise ValueError("Expected a matching development record")
    rows = [r for r in lead["evidence"] if r["market"] == card["market"]]
    if len(rows) != 1 or rows[0]["locale"] != card["locale"]:
        raise ValueError("Expected exactly one record for the selected market and locale")
    row = rows[0]
    checked = assess(qid, row)
    facts = {"target_locale": card["locale"], "language_signal": row["language_evidence"]}
    refs = {"language_signal": checked["source_url"]}
    book = checked["title_evidence"]
    if book:
        facts["catalogue_title"] = book["title"]
        refs["catalogue_title"] = book["source_url"]
    # A title may identify an author. This is minimisation, not anonymisation.
    # A catalogue title alone does not establish genre or original language.
    return facts, refs


def summarize(cards, leads):
    by_id = {a["wikidata_id"]: a for a in leads}
    if len(by_id) != len(leads) or len({c["wikidata_id"] for c in cards}) != len(cards):
        raise ValueError("Duplicate IDs")
    groups = {}
    for card in cards:
        facts, _ = packet(card, by_id[card["wikidata_id"]])
        groups.setdefault(card["market"], []).append(facts)
    result = {}
    for market, rows in sorted(groups.items()):
        counts = Counter(json.dumps(r, sort_keys=True) for r in rows)
        result[market] = dict(
            authors=len(rows),
            writing_confirmed=sum(r["language_signal"] == "writing_confirmed" for r in rows),
            with_title=sum("catalogue_title" in r for r in rows),
            distinct_inputs=len(counts),
            largest_identical_group=max(counts.values()),
        )
    return result


def main():
    folder, cards = workspace()  # checks frozen snapshot and sample assignment
    if len(cards) != 21 or sorted(Counter(c["market"] for c in cards).values()) != [7, 7, 7]:
        raise ValueError("Unexpected development split")
    report = summarize(cards, read(folder / "frozen_inputs.json"))
    print(json.dumps(report, indent=2))
    print("Development inputs:", len(cards))
    print("Distinct inputs:", sum(g["distinct_inputs"] for g in report.values()))
    print("No label files read. No network calls. No files written by this audit.")


if __name__ == "__main__":
    main()
