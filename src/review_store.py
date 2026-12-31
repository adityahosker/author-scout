"""Single-reviewer local storage. Keep the CLI's current-label format."""
from datetime import datetime, timezone
from urllib.parse import urlsplit

import yaml
from src.labeling import ROOT, VERSION, LABELS, digest, read, select, valid_link, write

FIELDS = ("Identity matches", "Published fiction", "Original target language",
          "Established track record", "Market connection")
OPTIONS = ("Unknown", "Yes", "No")
GAPS = ("Identity", "Fiction", "Language", "Track record", "Market", "Conflicting sources",
        "Time limit", "Other")


def workspace(root=ROOT):
    cfg = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8-sig"))
    folder = root / cfg["paths"]["processed"] / "review_v1"
    markets = {m["country"]: m["locale"] for m in cfg["markets"].values()}
    manifest = read(folder / "manifest.json")
    frozen = read(folder / "frozen_inputs.json")
    if (manifest["version"] != VERSION or digest(frozen) != manifest["frozen"]
            or select(frozen, markets) != manifest["cards"]):
        raise ValueError("Sample changed. Stop and inspect the original files.")
    return folder, [c for c in manifest["cards"] if c["split"] == "dev"]


def current(folder, card):
    path = folder / "dev" / (card["wikidata_id"] + ".json")
    if not path.exists():
        return None
    row = read(path)
    if row["wikidata_id"] != card["wikidata_id"] or row["version"] != VERSION:
        raise ValueError("Unexpected decision file")
    return row


def save(folder, card, expected, code, checks, sources, reason, gap, seconds):
    if card["split"] != "dev" or card not in read(folder / "manifest.json")["cards"]:
        raise ValueError("Only development cards can be saved")
    old = current(folder, card)
    if digest(old) != expected:
        raise ValueError("Record changed. Reload this page to review the latest decision.")
    if code not in LABELS or len(reason.strip()) < 10 or seconds <= 0:
        raise ValueError("Choose a label, run the timer and give a brief reason.")
    if set(checks) != set(FIELDS) or any(x not in OPTIONS for x in checks.values()):
        raise ValueError("Invalid checklist")
    if code == "q" and set(checks.values()) != {"Yes"}:
        raise ValueError("Q requires Yes for all five criteria.")
    if code == "n" and "No" not in checks.values():
        raise ValueError("N needs a documented contradiction. Use Unknown for missing evidence.")
    if code == "u" and gap not in GAPS:
        raise ValueError("Choose the main uncertainty.")
    links = list(dict.fromkeys([card["url"]] + [x.strip() for x in sources if x.strip()]))
    if not all(valid_link(x) for x in links):
        raise ValueError("Use one full public HTTP(S) URL per line, without credentials.")
    if code != "u" and not any(urlsplit(x).hostname.split(".")[-2:] != ["wikidata", "org"]
                               for x in links):
        raise ValueError("Add an independent source outside Wikidata for Q or N.")
    history = [] if old is None else [*old.get("history", []),
                                      {k: v for k, v in old.items() if k != "history"}]
    record = dict(wikidata_id=card["wikidata_id"], version=VERSION, label=LABELS[code],
                  sources=links, reason=reason.strip(), checks=checks, history=history,
                  uncertainty=gap if code == "u" else None,
                  saved_utc=datetime.now(timezone.utc).isoformat(),
                  review_seconds=old["review_seconds"] if old else round(seconds, 2),
                  revision_seconds=round(seconds, 2) if old else 0)
    (folder / "dev").mkdir(exist_ok=True)
    write(folder / "dev" / (card["wikidata_id"] + ".json"), record)
    return record
