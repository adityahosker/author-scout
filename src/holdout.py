"""Blinded test decisions. No prediction generation or display."""
import argparse
import math
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import urlsplit

import yaml

from src.labeling import ROOT, LABELS, digest, read, valid_link, write
from src.review_store import FIELDS, OPTIONS, workspace

FILES = ("docs/evaluation_v1.md", "src/dev_score.py", "src/work_evidence.py",
         "src/novel_evidence.py", "src/evidence_audit.py", "src/baseline.py",
         "src/labeling.py", "src/local_probe.py", "src/review_store.py",
         "src/holdout.py", "tools/review/holdout.py")


def now():
    return datetime.now(timezone.utc).isoformat()


def verdict(checks):
    if set(checks) != set(FIELDS) or any(x not in OPTIONS for x in checks.values()):
        raise ValueError("Complete all five checks.")
    return "n" if "No" in checks.values() else "u" if "Unknown" in checks.values() else "q"


def validate(checks, urls, note, seconds):
    code = verdict(checks)
    if not math.isfinite(seconds) or seconds < 1:
        raise ValueError("Start the review timer first.")
    if len(note.strip()) < 15:
        raise ValueError("Explain what the sources establish or what remains unknown.")
    if not urls or not all(valid_link(x) for x in urls):
        raise ValueError("Use one full public source URL per line.")
    hosts = [urlsplit(x).hostname.rstrip(".").lower() for x in urls]
    if code != "u" and not any(h != "wikidata.org" and not h.endswith(".wikidata.org")
                               for h in hosts):
        raise ValueError("Cite an independent supporting page outside Wikidata.")
    return LABELS[code]


def setup(root=ROOT, freeze=False):
    folder, dev = workspace(root)
    manifest = read(folder / "manifest.json")
    cards = [c for c in manifest["cards"] if c["split"] == "test"]
    if (len(dev) != 21 or Counter(c["market"] for c in cards) !=
            {"France": 10, "Germany": 10, "Mexico": 10}):
        raise ValueError("Unexpected sample. Keep the original files.")
    if any((folder / "test").glob("*.json")):
        raise ValueError("Earlier test decisions found. Stop and inspect their origin.")
    target = folder / "holdout_v1"
    path = target / "protocol.json"
    cfg = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8-sig"))
    # Read only the recorded model identity from the development checkpoint.
    model_id = read(folder / "dev_calls_v1.json")["model_id"]
    if not model_id:
        raise ValueError("Missing development model identity.")
    spec = dict(manifest=digest(manifest), model=cfg["llm"]["model"], model_id=model_id,
                files={p: digest((root / p).read_text(encoding="utf-8-sig")) for p in FILES})
    if not path.exists():
        if not freeze or (target.exists() and any(target.iterdir())):
            raise ValueError("Missing protocol. Run freeze once in a clean review directory.")
        target.mkdir(exist_ok=True)
        write(path, dict(spec=spec, frozen_utc=now()))
    if read(path)["spec"] != spec:
        raise ValueError("Protocol, model or inputs changed. Preserve the original files.")
    return target, cards


def load(folder, cards):
    found = {}
    ids = {c["wikidata_id"] for c in cards}
    for path in sorted((folder / "decisions").glob("*.json")):
        record = read(path)
        q = path.stem
        if q not in ids or record["wikidata_id"] != q:
            raise ValueError("Unexpected decision ID.")
        label = validate(record["checks"], record["sources"], record["reason"],
                         record["review_seconds"])
        if label != record["label"] or record["manual"] is not True:
            raise ValueError("Invalid decision.")
        found[q] = record
    lock = folder / "seal.json"
    if lock.exists() and read(lock)["digest"] != digest([read(folder / "protocol.json"), found]):
        raise ValueError("Sealed decisions changed. Stop.")
    return found


def save(folder, card, expected, checks, urls, note, seconds, manual):
    if (folder / "seal.json").exists():
        raise ValueError("Review is sealed.")
    if card["split"] != "test" or card not in read(folder.parent / "manifest.json")["cards"]:
        raise ValueError("Only original test cards are accepted.")
    if manual is not True:
        raise ValueError("Confirm an independent review before saving.")
    q = card["wikidata_id"]
    path = folder / "decisions" / (q + ".json")
    old = read(path) if path.exists() else None
    if digest(old) != expected:
        raise ValueError("Record changed. Reload before editing.")
    sources = list(dict.fromkeys([s.strip() for s in urls if s.strip()] + [card["url"]]))
    label = validate(checks, sources, note, seconds)
    history = [] if not old else old["history"] + [{k: v for k, v in old.items() if k != "history"}]
    record = dict(wikidata_id=q, label=label, checks=checks, sources=sources, reason=note.strip(),
                  manual=True, saved_utc=now(), history=history,
                  review_seconds=round(seconds + (old or {}).get("review_seconds", 0), 2))
    path.parent.mkdir(exist_ok=True)
    write(path, record)


def seal(folder, cards):
    records = load(folder, cards)
    if len(cards) != 30 or len(records) != 30:
        raise ValueError("Complete all 30 records before sealing.")
    path = folder / "seal.json"
    if not path.exists():
        write(path, dict(sealed_utc=now(), digest=digest([read(folder / "protocol.json"), records])))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["freeze", "status", "seal"])
    action = parser.parse_args().action
    folder, cards = setup(freeze=action == "freeze")
    if action == "seal":
        seal(folder, cards)
    rows = load(folder, cards)
    print("Protocol frozen:", read(folder / "protocol.json")["frozen_utc"])
    print("Test sample:", dict(Counter(c["market"] for c in cards)))
    print(f"Saved {len(rows)}/30 | Sealed:", (folder / "seal.json").exists())
    print("Active minutes:", round(sum(r["review_seconds"] for r in rows.values()) / 60, 2))


if __name__ == "__main__":
    main()
