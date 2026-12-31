"""Blinded review, v1. Generate once from the last successful cleaned snapshot."""
import argparse
import hashlib
import json
import re
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

import yaml

ROOT = Path(__file__).resolve().parents[1]
VERSION = "author-scout-review-1"
LABELS = {"q": "qualified", "n": "not_qualified", "u": "insufficient_evidence"}


def key(purpose, qid):
    return hashlib.sha256(f"{VERSION}|{purpose}|{qid}".encode()).hexdigest()


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def select(leads, markets):
    if len(markets) != 3:
        raise ValueError("Expected three markets")
    pools = {market: [] for market in sorted(markets)}
    seen = set()
    for lead in leads:
        qid = lead["wikidata_id"]
        if qid in seen or not re.fullmatch(r"Q[1-9][0-9]*", qid):
            raise ValueError("Duplicate or invalid author ID")
        seen.add(qid)
        rows = lead["evidence"]
        if not rows or any(r["wikidata_id"] != qid or r["market"] not in pools
                           or r["source_url"] != f"https://www.wikidata.org/wiki/{qid}"
                           or r["enrichment_status"] not in ("checked", "not_selected")
                           for r in rows):
            raise ValueError("Invalid source, market or partial evidence")
        # One person can only appear once. Assign multi-market people before sampling.
        row = min(rows, key=lambda r: key("market-" + r["market"], qid))
        market = row["market"]
        pools[market].append(dict(wikidata_id=qid, name=lead.get("author_name"),
                                  market=market, locale=markets[market], url=row["source_url"]))
    pilot, rest = [], []
    for market, pool in pools.items():
        if len(pool) < 17:
            raise ValueError(f"{market} has fewer than 17 distinct authors")
        ordered = sorted(pool, key=lambda a: key("sample", a["wikidata_id"]))[:17]
        for i, card in enumerate(ordered):
            card["split"] = "dev" if i < 7 else "test"
            (pilot if i == 0 else rest).append(card)
    return pilot + sorted(rest, key=lambda a: key("display", a["wikidata_id"]))


def write(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def prepare(folder, leads, markets):
    path = folder / "manifest.json"
    if path.exists():
        saved = read(path)
        if saved["digest"] != digest(leads) or saved["cards"] != select(leads, markets):
            raise ValueError("Input changed. Original sample preserved. Use status, not a redraw.")
        return saved
    if folder.exists() and any(folder.iterdir()):
        raise ValueError("Review directory already contains files. Inspect before proceeding.")
    folder.mkdir(parents=True, exist_ok=True)
    cards = select(leads, markets)
    # Keep the original inputs for both methods. Never feed reviewer notes to a model.
    selected = {card["wikidata_id"] for card in cards}
    snapshot = [lead for lead in leads if lead["wikidata_id"] in selected]
    manifest = dict(version=VERSION, digest=digest(leads), cards=cards, frozen=digest(snapshot))
    write(folder / "frozen_inputs.json", snapshot)
    write(path, manifest)
    return manifest


def valid_link(url):
    try:
        parts = urlsplit(url)
        return bool(parts.scheme in ("http", "https") and parts.hostname and
                    "@" not in parts.netloc and not re.search(r"\s", url))
    except ValueError:
        return False


def review(folder, card):
    qid = card["wikidata_id"]
    path = folder / card["split"] / (qid + ".json")
    if path.exists():
        return True
    print("\n", card["market"], card["locale"], "|", card["name"] or "(name missing)")
    print(card["url"])
    print("Q = qualified | N = contrary evidence | U = insufficient evidence | X = pause")
    start = time.perf_counter()
    while True:
        label = input("Decision: ").strip().lower()
        if label == "x":
            return False
        if label in LABELS:
            break
    while True:
        links = input("Public source URLs separated by spaces (Enter for Wikidata only): ").split()
        links = list(dict.fromkeys([card["url"], *links]))
        if all(map(valid_link, links)) and (label == "u" or len(links) >= 2):
            break
        print("Use full public URLs. Q and N require an additional independent source.")
    while True:
        note = input("Brief evidence or what could not be verified: ").strip()
        if len(note) >= 10:
            break
    seconds = round(time.perf_counter() - start, 2)
    if input("Save? [y/N] ").strip().lower() != "y":
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    write(path, dict(wikidata_id=qid, label=LABELS[label], sources=links,
                     reason=note, review_seconds=seconds, version=VERSION))
    print(f"Saved ({seconds:.1f} s).")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "pilot", "status"])
    action = parser.parse_args().action
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8-sig"))
    data = ROOT / cfg["paths"]["processed"]
    folder = data / "review_v1"
    markets = {m["country"]: m["locale"] for m in cfg["markets"].values()}
    if action == "prepare":
        prepare(folder, read(data / "authors_clean.json"), markets)
    if not (folder / "manifest.json").exists():
        raise SystemExit("Run prepare first.")
    manifest = read(folder / "manifest.json")
    frozen = read(folder / "frozen_inputs.json")
    cards = manifest["cards"]
    if (manifest["version"] != VERSION or digest(frozen) != manifest["frozen"]
            or select(frozen, markets) != cards):
        raise SystemExit("Frozen inputs or assignment changed. Stop and inspect.")
    print("Sample:", len(cards), dict(Counter(c["market"] for c in cards)))
    print("Split:", dict(Counter(c["split"] for c in cards)))
    if action == "pilot":
        for card in cards[:3]:
            if not review(folder, card):
                break
    done = [c for c in cards if (folder / c["split"] / (c["wikidata_id"] + ".json")).exists()]
    print(f"Saved decisions: {len(done)}/{len(cards)}")
    for c in cards[:3]:
        path = folder / "dev" / (c["wikidata_id"] + ".json")
        if path.exists():
            result = read(path)
            print("Pilot", c["market"], result["label"], result["review_seconds"], "seconds")


if __name__ == "__main__":
    main()
