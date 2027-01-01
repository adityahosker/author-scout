"""One sealed evaluation. Only the report stage joins predictions with judgements."""
import argparse
import time
from collections import Counter
from math import sqrt

import requests
import yaml
from dotenv import load_dotenv

from src import dev_score as scoring, holdout, work_evidence as works
from src.labeling import LABELS, ROOT, digest, read, write
from src.wikidata import fetch_wikidata

METHODS = ("baseline", "enriched", "ai")
CODES = {value: key.upper() for key, value in LABELS.items()}


def wilson(hits, n=10):
    if not 0 <= hits <= n or n <= 0:
        raise ValueError("Invalid sample")
    z = 1.959963984540054
    p = hits / n
    center = p + z*z/(2*n)
    radius = z * sqrt((p*(1-p) + z*z/(4*n))/n)
    return [round(max(0, (center-radius)/(1+z*z/n)), 4),
            round(min(1, (center+radius)/(1+z*z/n)), 4)]


def compare(pred, labels, market, method):
    order = sorted((q for q in pred if pred[q][method] is not None),
                   key=lambda q: (-pred[q][method], scoring.key_for_tie(q)))
    top = order[:10]
    counts = Counter(labels[q] for q in top)
    hit = counts["Q"]
    result = dict(eligible=len(order), top=top, counts={k: counts[k] for k in "QNU"},
                  verified_per_ten_slots=hit/10, precision=None, empty=10-len(top))
    result["markets"] = {}
    for m in sorted(set(market.values())):
        picked = [q for q in top if market[q] == m]
        result["markets"][m] = dict(selected=len(picked), hits=sum(labels[q]=="Q" for q in picked))
    if len(top) < 10:
        return result
    cutoff = pred[top[-1]][method]
    above = [q for q in order if pred[q][method] > cutoff]
    tied = [q for q in order if pred[q][method] == cutoff]
    slots = 10 - len(above)
    sure = sum(labels[q] == "Q" for q in above)
    qties = sum(labels[q] == "Q" for q in tied)
    result.update(precision=hit/10, wilson95=wilson(hit),
                  unknown_range=[hit/10, (hit+counts["U"])/10],
                  cutoff=cutoff, tied=len(tied), slots=slots,
                  tie_hits=[sure + max(0, slots-(len(tied)-qties)), sure + min(slots, qties)],
                  vs_random_pp=round(100*(hit/10-list(labels.values()).count("Q")/len(labels)), 2))
    return result


def store(path, data):
    if path.exists():
        raise ValueError("Refusing to overwrite " + path.name)
    write(path, dict(data=data, checksum=digest(data)))


def restore(path):
    obj = read(path)
    if obj["checksum"] != digest(obj["data"]):
        raise ValueError("Changed artifact: " + path.name)
    return obj["data"]


def context(root=ROOT):
    folder, cards = holdout.setup(root)
    seal = folder / "seal.json"
    if not seal.exists():
        raise ValueError("Seal the completed review first.")
    spec = read(folder / "protocol.json")["spec"]
    if (len(cards) != 30 or len({c["wikidata_id"] for c in cards}) != 30 or
            any(c["split"] != "test" or works.LOCALES.get(c["market"]) != c["locale"]
                for c in cards)):
        raise ValueError("Invalid test cards")
    out = folder / "evaluation_v1"
    out.mkdir(exist_ok=True)
    # Bind every artifact to this seal, method and evaluator version.
    signature = digest([spec, read(seal), (root / "src/final_eval.py").read_text(encoding="utf-8-sig")])
    return folder, cards, out, spec, signature


def inputs(folder, cards, out, signature, fetch=None):
    frozen = read(folder.parent / "frozen_inputs.json")
    leads = {r["wikidata_id"]: r for r in frozen}
    rows = {}
    seconds = 0
    for market, locale in works.LOCALES.items():
        # Frozen helpers require the dev marker. Use transient compatibility copies
        # of validated test cards only. The manifest and split never change.
        batch = [dict(c, split="dev") for c in cards if c["market"] == market and c["split"] == "test"]
        if len(batch) != 10:
            raise ValueError("Expected ten test authors per market")
        query = works.query(batch)
        path = out / (market + ".json")
        token = digest([query, signature])
        if not path.exists():
            if fetch is None or (out / "ready.json").exists():
                raise ValueError("Missing market snapshot. Check preparation.")
            start = time.perf_counter()
            raw = fetch(query)
            works.collect(batch, raw)
            store(path, dict(token=token, captured=holdout.now(), response=raw,
                             seconds=round(time.perf_counter()-start, 3)))
        snap = restore(path)
        if snap["token"] != token:
            raise ValueError("Market snapshot mismatch")
        seconds += snap["seconds"]
        grouped = works.collect(batch, snap["response"])
        for card in batch:
            q = card["wikidata_id"]
            counts, sources = works.describe(q, grouped[q], locale)
            rows[q] = scoring.prepare(card, leads[q], dict(counts=counts, sources=sources))
    ready = out / "ready.json"
    info = dict(signature=signature, rows=digest(rows), enrichment_s=round(seconds, 3))
    if not ready.exists() and fetch is not None:
        store(ready, info)
    if restore(ready) != info or len(rows) != 30:
        raise ValueError("Evidence changed")
    return rows, info


def predict(out, rows, spec, info, session=None):
    model, mid = spec["model"], spec["model_id"]
    requests_by_key, keys = {}, {}
    for q, row in rows.items():
        body = scoring.request(model, row)
        k = digest([info, mid, body])
        requests_by_key[k] = body
        keys[q] = k
    calls = out / "calls"
    calls.mkdir(exist_ok=True)
    path = out / "predictions.json"
    replies = {}
    checked = False
    for i, (k, body) in enumerate(requests_by_key.items(), 1):
        checkpoint = calls / (k + ".json")
        if not checkpoint.exists():
            if session is None or path.exists():
                raise ValueError("Missing checkpoint. Preserve existing files.")
            if not checked:
                tag = session.get(scoring.URL.replace("/chat", "/tags"), timeout=10, allow_redirects=False)
                if tag.status_code != 200 or not any(
                        model in (m.get("name"), m.get("model")) and m.get("digest") == mid
                        for m in tag.json()["models"]):
                    raise ValueError("Ollama model differs from frozen model.")
                checked = True
            reply = scoring.infer(session, body)
            store(checkpoint, dict(request_id=k, reply=reply))
            print(f"Saved request {i}/{len(requests_by_key)}", flush=True)
        saved = restore(checkpoint)
        if saved["request_id"] != k:
            raise ValueError("Request mismatch")
        replies[k] = saved["reply"]
    results = {}
    for q, row in rows.items():
        reply = replies[keys[q]]
        result = scoring.evaluate(row, None if reply["truncated"] else reply["raw"])
        if reply["truncated"]:
            result["status"] = "truncated"
        results[q] = dict(**result, request_id=keys[q])
    data = dict(results=results, requests=len(replies), model_id=mid,
                inference_s=round(sum(r["seconds"] for r in replies.values()), 3))
    if not path.exists() and session is not None:
        store(path, data)
    if restore(path) != data:
        raise ValueError("Predictions differ from the original artifacts")
    return data


def report(folder, cards, out, data, info):
    pred = data["results"]
    market = {c["wikidata_id"]: c["market"] for c in cards}
    decisions = holdout.load(folder, cards)  # checks seal before using labels
    if set(pred) != set(decisions) or set(pred) != set(market) or len(pred) != 30:
        raise ValueError("Incomplete evaluation join")
    labels = {q: CODES[r["label"]] for q, r in decisions.items()}
    seconds = round(sum(r["review_seconds"] for r in decisions.values()), 2)
    n = list(labels.values()).count("Q")
    metrics = {name: compare(pred, labels, market, name) for name in METHODS}
    coverage = {m: dict(Counter(pred[q]["status"] for q in pred if market[q] == m))
                for m in sorted(set(market.values()))}
    ai = metrics["ai"]["precision"]
    delta = None if ai is None else round(100*(ai-metrics["enriched"]["precision"]), 2)
    final = dict(protocol=info, labels=dict(Counter(labels.values())), random=n/30,
                 methods=metrics, ai_minus_enriched_pp=delta, coverage=coverage,
                 active_seconds=seconds, seconds_per_Q=round(seconds/n, 2) if n else None,
                 inference_s=data["inference_s"], requests=data["requests"],
                 limitations="Exploratory, one reviewer, some incomplete checks and brief notes.")
    path = out / "report.json"
    if not path.exists():
        store(path, final)
    if restore(path) != final:
        raise ValueError("Report changed")
    print(final["limitations"])
    print("Labels", final["labels"], f"Random expectation {n/30:.1%}")
    print("AI outcomes by market", coverage)
    for method, r in metrics.items():
        print(method, "eligible", r["eligible"], "top counts", r["counts"], "empty slots", r["empty"])
        if r["precision"] is None:
            print("P@10 unavailable. Verified per 10 slots:", r["verified_per_ten_slots"])
        else:
            print("P@10", r["precision"], "Wilson 95%", r["wilson95"], "vs random pp", r["vs_random_pp"])
            print("U range", r["unknown_range"], "cutoff", r["cutoff"], "choosing",
                  r["slots"], "of", r["tied"], "possible hits", r["tie_hits"])
        print("Within global top ten", r["markets"])
    print("AI minus enriched (percentage points):", delta)
    print("Manual seconds", seconds, "per Q", final["seconds_per_Q"])
    print("Enrichment seconds", info["enrichment_s"], "inference seconds", data["inference_s"])
    print("Report saved locally:", path)
    return final


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=["prepare", "score", "report"])
    stage = parser.parse_args().stage
    folder, cards, out, spec, signature = context()
    fetch = None
    if stage == "prepare":
        load_dotenv(ROOT / ".env")
        cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8-sig"))
        def fetch(query):
            return fetch_wikidata(query, cfg)
    rows, info = inputs(folder, cards, out, signature, fetch)
    if stage == "prepare":
        print("Frozen evidence for", len(rows), "authors. No labels read.")
    elif stage == "score":
        with requests.Session() as session:
            session.trust_env = False
            data = predict(out, rows, spec, info, session)
        print("Predictions locked:", len(data["results"]), "distinct requests:", data["requests"])
    else:
        report(folder, cards, out, predict(out, rows, spec, info), info)


if __name__ == "__main__":
    main()
