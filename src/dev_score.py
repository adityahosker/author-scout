"""Development-only review priority. No label access or database writes."""
import argparse
import json
import re
import time
from collections import Counter

import requests
import yaml

from src.baseline import VERSION
from src.evidence_audit import packet
from src.labeling import ROOT, digest, read, write
from src.local_probe import URL, payload
from src.novel_evidence import BASE, LANG, LOCALES, validate
from src.review_store import workspace
from src.work_evidence import FIELDS, describe

SYSTEM = """Prioritize research on established fiction writers for a target language.
Use ONLY the supplied evidence. Return JSON with integer score and one reason code
from the supplied keys. Pick the most important supported reason.
0 no positive evidence, 1 weak lead, 2 plausible lead, 3 promising, 4 strongest.
Reserve 3 and 4 for a novel signal or recorded writing language plus a catalogue title.
Reserve 4 for both novel evidence and recorded writing language.
Literary records alone are weak. Work language alone cannot establish original language.
Missing evidence is uncertainty. This is research priority, never permission to contact."""
TEXT = {
    "writing": "Wikidata records the target writing language.",
    "unknown": "The target writing language needs verification in this snapshot.",
    "catalogue": "A cross-verified Open Library profile links to a title.",
    "literary": "A literary work is credited, with no explicit novel signal on that item.",
    "novel": "A credited work has an explicit novel signal.",
    "listed": "A credited novel lists the target language. Original language needs checking.",
}


def prepare(card, lead, saved):
    q = card["wikidata_id"]
    facts, refs = packet(card, lead)
    # Rebuild counts from source rows. Never trust a summary on its own.
    works = {}
    for s in saved["sources"]:
        url = s["work_url"]
        if (s["author_url"] != BASE + q or url in works or
                not re.fullmatch(re.escape(BASE) + r"Q[1-9][0-9]*", url)):
            raise ValueError("Mismatched or repeated source")
        record = {}
        for field in (*FIELDS, "route"):
            vals = s[field]
            if not isinstance(vals, list) or any(not isinstance(v, str) for v in vals):
                raise ValueError("Bad evidence list")
            if field == "route":
                if not vals or set(vals) - {"P50", "P800"}:
                    raise ValueError("Bad route")
            elif any(not re.fullmatch(r"Q[1-9][0-9]*", v) for v in vals):
                raise ValueError("Bad item")
            record[field] = set(vals)
        works[url] = record
    locale = card["locale"]
    counts, sources = describe(q, {u.removeprefix(BASE): v for u, v in works.items()}, locale)
    if saved != {"counts": counts, "sources": sources}:
        raise ValueError("Work evidence disagrees with sources")
    links = {"writing" if facts["language_signal"] == "writing_confirmed" else "unknown":
             [refs["language_signal"]]}
    if "catalogue_title" in refs:
        links["catalogue"] = [refs["catalogue_title"]]
    for s in sources:
        kind = s["category"]
        if kind in ("novel_signal", "literary_only"):
            code = "novel" if kind == "novel_signal" else "literary"
            links.setdefault(code, []).append(s["work_url"])
            if code == "novel" and LANG[locale] in s["language"]:
                links.setdefault("listed", []).append(s["work_url"])
    return dict(locale=locale, links=links, counts=counts)


def request(model, row):
    # Only locale, counts and allowed reasons enter the model.
    reasons = {k: TEXT[k] for k in sorted(row["links"])}
    facts = dict(locale=row["locale"], counts=row["counts"], reasons=reasons)
    body = payload(model, json.dumps(facts, sort_keys=True))
    body["messages"][0]["content"] = SYSTEM
    body["format"] = dict(type="object", additionalProperties=False,
                          required=["score", "reason"], properties={
                              "score": dict(type="integer", enum=list(range(5))),
                              "reason": dict(type="string", enum=list(reasons))})
    return body


def scores(row):
    # The original Step 5B language+title rule and a comparator with equal inputs.
    links = row["links"]
    old = int("writing" in links) + int("catalogue" in links)
    extra = 2 * int("novel" in links) + int("listed" in links) + int("literary" in links)
    return old, old + extra


def unique_keys(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return dict(pairs)


def evaluate(row, raw):
    old, rule = scores(row)
    result = dict(baseline=old, enriched=rule, ai=None, status="invalid",
                  reason=None, sources=[])
    try:
        obj = json.loads(raw, object_pairs_hook=unique_keys)
    except (TypeError, ValueError):
        return result
    if not isinstance(obj, dict) or set(obj) != {"score", "reason"}:
        return result
    n, code = obj["score"], obj["reason"]
    links = row["links"]
    if type(n) is not int or n not in range(5) or not isinstance(code, str) or code not in links:
        return result
    if ((n > 0 and not rule) or (n >= 3 and "novel" not in links and old < 2)
            or (n == 4 and ("novel" not in links or "writing" not in links))):
        result["status"] = "unsupported_score"
        return result
    result.update(ai=n, status="valid", reason=TEXT[code], sources=links[code])
    return result


def load_rows():
    folder, cards = workspace()
    ids = validate(cards)
    if Counter(c["market"] for c in cards) != {m: 7 for m in LOCALES}:
        raise ValueError("Unexpected development split")
    saved = read(folder / "works_dev_v2.json")
    if sorted(saved) != ids:
        raise ValueError("Work IDs must exactly match the development set")
    leads = {a["wikidata_id"]: a for a in read(folder / "frozen_inputs.json")}
    rows = {}
    for card in cards:
        q = card["wikidata_id"]
        rows[q] = prepare(card, leads[q], saved[q])
    return folder, rows


def infer(session, body):
    start = time.perf_counter()
    response = session.post(URL, json=body, timeout=(5, 240), allow_redirects=False)
    if response.status_code != 200:
        raise ValueError(f"Ollama HTTP {response.status_code}")
    reply = response.json()
    if reply.get("error") or reply.get("done") is not True:
        raise ValueError("Incomplete Ollama response")
    raw = reply["message"]["content"]
    if not isinstance(raw, str):
        raise ValueError("Unexpected Ollama response")
    return dict(raw=raw, truncated=reply.get("done_reason") == "length",
                seconds=round(time.perf_counter() - start, 3))


def run(folder, rows, model, session=None):
    bodies = {q: request(model, row) for q, row in rows.items()}
    keys = {q: digest(body) for q, body in bodies.items()}
    jobs = {keys[q]: body for q, body in bodies.items()}
    path = folder / "dev_calls_v1.json"
    signature = digest([keys, rows])
    state = read(path) if path.exists() else dict(signature=signature, calls={})
    calls = state["calls"]
    if (state["signature"] != signature or not isinstance(calls, dict)
            or set(calls) - set(jobs) or (calls and not state.get("model_id"))):
        raise ValueError("Checkpoint mismatch. Preserve the files for diagnosis.")
    for k, entry in calls.items():
        if entry["checksum"] != digest([k, state["model_id"], entry["reply"]]):
            raise ValueError("Damaged checkpoint")
    print(f"Authors={len(rows)} distinct requests={len(jobs)} reused={len(calls)}")
    if len(calls) < len(jobs):
        if session is None:
            raise ValueError("Incomplete run. Resume without --report.")
        tags = session.get(URL.replace("/chat", "/tags"), timeout=10, allow_redirects=False)
        if tags.status_code != 200:
            raise ValueError("Cannot list Ollama models")
        mid = next((m.get("digest") for m in tags.json()["models"]
                    if model in (m.get("name"), m.get("model"))), None)
        if not mid or state.setdefault("model_id", mid) != mid:
            raise ValueError("Missing or changed model")
        for k, body in jobs.items():
            if k in calls:
                continue
            reply = infer(session, body)
            calls[k] = dict(reply=reply, checksum=digest([k, mid, reply]))
            write(path, state)
            print(f"Saved {len(calls)}/{len(jobs)} in {reply['seconds']}s", flush=True)
    results = {}
    for q, row in rows.items():
        reply = calls[keys[q]]["reply"]
        result = evaluate(row, None if reply["truncated"] else reply["raw"])
        if reply["truncated"]:
            result["status"] = "truncated"
        results[q] = dict(**result, locale=row["locale"], request_id=keys[q])
    report(results, state)
    if session is not None:
        write(folder / "dev_scores_v1.json", results)
    return results


def report(results, state):
    calls = state["calls"]
    print("Recorded model:", state["model_id"])
    print("Original inference seconds:", round(sum(v["reply"]["seconds"] for v in calls.values()), 2))
    print("Author outcomes:", dict(Counter(r["status"] for r in results.values())))
    print("AI scores:", dict(Counter(r["ai"] for r in results.values())))
    tops = {}
    for method in ("baseline", "enriched", "ai"):
        # Same stable tie order as Step 5B. Abstentions never fill a slot.
        ranking = sorted((q for q, r in results.items() if r[method] is not None),
                         key=lambda q: (-results[q][method], key_for_tie(q)))
        tops[method] = set(ranking[:10])
        tied = sum(results[q][method] == results[ranking[9]][method] for q in ranking) if len(ranking) >= 10 else 0
        print(method, "top:", *ranking[:10], "tied at cutoff:", tied)
    if len(tops["ai"]) == 10:
        for method in ("baseline", "enriched"):
            print(method, "overlap with AI:", len(tops[method] & tops["ai"]), "/10")
    else:
        print("Too few valid AI results for top-10 comparison.")
    for q, r in results.items():
        print(q, r["locale"], r["baseline"], r["enriched"], r["ai"], r["status"],
              r["reason"] or calls[r["request_id"]]["reply"]["raw"][:120])


def key_for_tie(q):
    import hashlib
    return hashlib.sha256(f"{VERSION}|{q}".encode()).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args()
    folder, rows = load_rows()
    model = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8-sig"))["llm"]["model"]
    if args.preview:
        print("Development authors:", len(rows))
        print("Distinct requests:", len({digest(request(model, r)) for r in rows.values()}))
        print(request(model, next(iter(rows.values())))["messages"][1]["content"])
    elif args.report:
        run(folder, rows, model)
    else:
        with requests.Session() as session:
            session.trust_env = False
            run(folder, rows, model, session)


if __name__ == "__main__":
    main()
