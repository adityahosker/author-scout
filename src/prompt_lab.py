"""Step 6B.1. Run python -m src.prompt_lab or python -m src.prompt_lab --report."""
import argparse
import hashlib
import itertools
import json
import statistics
import time

import requests
import yaml

from src.local_probe import CHOICES, ROOT, SYSTEM, URL, metrics, parse, payload

# All examples and cases are synthetic. No author files are opened.
RULES = SYSTEM + (
    " Test the original language only. First look for explicit evidence about the "
    "original text. If absent, choose unknown. A translation INTO Spanish only "
    "counts as contradicted if another original language is explicit. A translation "
    "FROM an explicitly Spanish original counts as confirmed. Ignore location, "
    "names, fluency, editions and popularity when deciding original language."
)
DEMOS = (
    ("The first manuscript of Reed was composed in Spanish.", "confirmed"),
    ("Storm is available in Spanish and sold in Bogotá.", "unknown"),
    ("The original text of Kite was written in Danish.", "contradicted"),
)
# Each row below is (synthetic evidence, reference answer). Never send the reference.
CASES = (
    ("The author's diary says she wrote Valley in Spanish.", "confirmed"),
    ("A Madrid bookshop sells Lantern in Spanish.", "unknown"),
    ("Pines was composed in Portuguese. A Spanish edition followed.", "contradicted"),
    ("The original language of Mirror is Italian.", "contradicted"),
    ("Rain was translated into French from the original Spanish novel.", "confirmed"),
    ("Bridge has editions in both Catalan and Spanish.", "unknown"),
    ("The author of Glass is a bilingual Spanish and English speaker.", "unknown"),
    ("The writer lives in Chile and composed Tower in German.", "contradicted"),
    ("The catalogue lists the original language of Clay as Spanish.", "confirmed"),
    ("River was first written in Spanish and published in English translation.", "confirmed"),
    ("The translator worked from the original Korean text of Meadow.", "contradicted"),
    ("The Spanish audiobook of Ash won a prize in Spain.", "unknown"),
    ("The novelist writes mostly in Spanish. No language is listed for Wind.", "unknown"),
    ("Despite a French title, the original text of Gate is in Spanish.", "confirmed"),
    ("The Spanish-speaking novelist wrote Shore entirely in Polish.", "contradicted"),
    ("The original manuscript of Fern is in Dutch. The cover is in Spanish.", "contradicted"),
    ("Copper was first published in Mexico by a Spanish-language publisher.", "unknown"),
    ("The author lives in Japan but composed Clock entirely in Spanish.", "confirmed"),
)
VARIANTS = ("V1", "V2", "V3")
INVALID = "invalid"


def request_body(model, variant, evidence):
    body = payload(model, evidence)
    if variant == "V1":
        return body
    if variant not in VARIANTS:
        raise ValueError("Unknown prompt")
    messages = [{"role": "system", "content": RULES}]
    if variant == "V3":
        for text, answer in DEMOS:
            messages.extend([{"role": "user", "content": text},
                             {"role": "assistant", "content": json.dumps({"decision": answer})}])
    body["messages"] = messages + [{"role": "user", "content": evidence}]
    return body


def schedule(model):
    # Each class sees all six prompt orders once to distribute warm-cache effects.
    orders = list(itertools.permutations(VARIANTS))
    seen = dict.fromkeys(CHOICES, 0)
    for i, (text, expected) in enumerate(CASES, 1):
        order = orders[seen[expected]]
        seen[expected] += 1
        for variant in order:
            yield f"{i:02}-{variant}", request_body(model, variant, text)


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


def infer(session, body):
    start = time.perf_counter()
    response = session.post(URL, json=body, timeout=(5, 240), allow_redirects=False)
    elapsed = time.perf_counter() - start
    if response.status_code != 200:
        raise ValueError(f"Ollama HTTP {response.status_code}: {response.text[:200]}")
    reply = response.json()
    if not isinstance(reply, dict) or reply.get("error") or reply.get("done") is not True:
        raise ValueError("Incomplete Ollama response")
    try:
        answer = parse(reply)
    except ValueError:
        answer = INVALID  # malformed model output remains a scored failure
    return dict(answer=answer, metrics=metrics(reply, elapsed))


def run(path, model, session=None):
    jobs = dict(schedule(model))
    signature = fingerprint([jobs, CASES])
    state = {"signature": signature, "model": model, "results": {}}
    if path.exists():
        state = json.loads(path.read_text(encoding="utf-8"))
        if state["signature"] != signature or state["model"] != model:
            raise ValueError("Changed experiment. Original run preserved.")
    results = state["results"]
    for job, result in results.items():
        if job not in jobs or result["answer"] not in CHOICES + [INVALID]:
            raise ValueError("Invalid saved result")
    if len(results) == len(jobs) or session is None:
        return state

    tags = session.get(URL.replace("/chat", "/tags"), timeout=10, allow_redirects=False)
    if tags.status_code != 200:
        raise ValueError("Could not read local model list")
    model_id = next((m.get("digest") for m in tags.json()["models"]
                     if m.get("name") == model or m.get("model") == model), None)
    if not model_id:
        raise ValueError(f"Missing local model: {model}")
    if state.setdefault("model_id", model_id) != model_id:
        raise ValueError("Model has changed. Refusing to mix runs.")
    print(f"Resuming at {len(results)}/{len(jobs)}. Warming up once, excluded from scores.")
    infer(session, payload(model, "The book is called Pond."))
    for job, body in jobs.items():
        if job in results:
            continue
        results[job] = infer(session, body)
        save(path, state)
        print(f"{len(results):2}/{len(jobs)}  {job}  {results[job]['answer']}", flush=True)
    return state


def report(state):
    data = state["results"]
    total = len(CASES) * len(VARIANTS)
    print("Model:", state["model"], state.get("model_id", "")[:12])
    if len(data) != total:
        print(f"Incomplete: {len(data)}/{total}. Resume with python -m src.prompt_lab")
        return
    print("Rows = expected. Columns = confirmed / unknown / contradicted / invalid")
    for variant in VARIANTS:
        matrix = {y: dict.fromkeys(CHOICES + [INVALID], 0) for y in CHOICES}
        errors, times, tokens = [], [], []
        for i, (_, y) in enumerate(CASES, 1):
            row = data[f"{i:02}-{variant}"]
            matrix[y][row["answer"]] += 1
            if row["answer"] != y:
                errors.append(i)
            times.append(row["metrics"]["wall_s"])
            tokens.append(row["metrics"]["input_tokens"])
        avg = round(statistics.mean(tokens), 1) if None not in tokens else "n/a"
        print(f"\n{variant} correct={len(CASES)-len(errors)}/{len(CASES)} "
              f"unknown_recall={matrix['unknown']['unknown']}/6 "
              f"median_s={statistics.median(times):.3f} mean_input_tokens={avg}")
        for label, counts in matrix.items():
            print(f"  {label:14}", *counts.values())
        print("  Missed case numbers:", errors)
    print("Synthetic only. Local API fees: INR 0")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", action="store_true", help="Read saved results offline")
    args = parser.parse_args()
    config = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8-sig"))
    model = config["llm"]["model"]
    path = ROOT / "data" / "experiments" / "prompt_lab_v1.json"
    if not args.report:
        path.parent.mkdir(exist_ok=True, parents=True)
    with requests.Session() as session:
        session.trust_env = False
        report(run(path, model, None if args.report else session))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, requests.RequestException, yaml.YAMLError) as exc:
        raise SystemExit(f"Stopped: {exc}. Inspect settings and saved results before resuming.") from None
