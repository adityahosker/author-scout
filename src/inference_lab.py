"""Offline synthetic diagnostic. Run python -m src.inference_lab [--report]."""
import argparse
import copy
import json
import re
import statistics
import time

import requests
import yaml

from src.local_probe import ROOT, URL, CHOICES, SYSTEM, metrics, payload
from src.prompt_lab import fingerprint, save

# Reference answers stay in Python. Never append them to the prompt.
CASES = (
    ("The original language of Maple is Spanish.", "confirmed"),
    ("The original language of Granite is French.", "contradicted"),
    ("The latest edition of Desert is in Spanish.", "unknown"),
    ("The novel was translated into Spanish from the original Greek text.", "contradicted"),
    ("The novelist speaks Spanish and grew up in Valencia.", "unknown"),
    ("This edition was translated into Polish from the original Spanish text.", "confirmed"),
    ("The publisher distributes the novel in Spain and Argentina.", "unknown"),
    ("The novelist first wrote the book in Spanish before revising it.", "confirmed"),
    ("The book was originally written in Italian and is now sold in Spanish.", "contradicted"),
)
ARMS = ("control", "free_json", "plain", "simple", "thinking")
SIMPLE = {"yes": "confirmed", "unsure": "unknown", "no": "contradicted"}
BAD = ("invalid", "truncated")


def make_body(model, arm, text):
    body = copy.deepcopy(payload(model, text))
    body["options"]["num_predict"] = 512   # same cap even with thinking disabled
    if arm == "thinking":
        body["think"] = True
    elif arm == "simple":
        prompt = SYSTEM
        for alias, label in SIMPLE.items():
            prompt = re.sub(r"\b" + label + r"\b", alias, prompt)
        body["messages"][0]["content"] = prompt
        body["format"]["properties"]["decision"]["enum"] = list(SIMPLE)
    elif arm in ("free_json", "plain"):
        del body["format"]
        if arm == "plain":
            body["messages"][0]["content"] = SYSTEM.replace(
                "Return a JSON object with key decision.", "Reply with exactly one decision word.")
    elif arm != "control":
        raise ValueError("Unrecognized variant")
    return body


def rule(text):
    """Narrow English pattern reference. Abstain for unsupported wording."""
    pattern = (r"(?:original language of [a-z]+ is |originally written in |"
               r"first wrote the book in |from the original )"
               r"(spanish|english|french|german|italian|greek|polish|portuguese)\b")
    found = set(re.findall(pattern, text.lower()))
    if len(found) != 1:
        return "unknown"
    return "confirmed" if "spanish" in found else "contradicted"


def decode(arm, reply):
    if not isinstance(reply, dict) or reply.get("error") or reply.get("done") is not True:
        raise ValueError("Incomplete server response. Resume after checking Ollama.")
    if reply.get("done_reason") == "length":
        return "truncated"
    msg = reply.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    if not isinstance(content, str):
        return "invalid"
    if arm == "plain":
        word = content.strip().lower().removesuffix(".")
    else:
        try:
            obj = json.loads(content)
        except ValueError:
            return "invalid"
        if not isinstance(obj, dict) or set(obj) != {"decision"}:
            return "invalid"
        word = obj["decision"]
    if not isinstance(word, str):
        return "invalid"
    if arm == "simple":
        return SIMPLE.get(word, "invalid")
    return word if word in CHOICES else "invalid"


def plan(model):
    for i, (text, _) in enumerate(CASES):
        offset = i % len(ARMS)
        for arm in ARMS[offset:] + ARMS[:offset]:
            yield f"{i+1:02}-{arm}", make_body(model, arm, text)


def call(session, arm, body):
    start = time.perf_counter()
    response = session.post(URL, json=body, timeout=(5, 240), allow_redirects=False)
    elapsed = time.perf_counter() - start
    if response.status_code != 200:
        raise ValueError(f"Local HTTP {response.status_code}. Check ollama ps and available RAM.")
    reply = response.json()
    decision = decode(arm, reply)
    # Keep the final category and timings only. No reasoning or raw response logs.
    return dict(answer=decision, metrics=metrics(reply, elapsed))


def run(path, model, session=None):
    jobs = dict(plan(model))
    signature = fingerprint([CASES, jobs, SIMPLE])
    state = {"signature": signature, "model": model, "results": {}}
    if path.exists():
        state = json.loads(path.read_text(encoding="utf-8"))
        if state.get("signature") != signature or state.get("model") != model:
            raise ValueError("Experiment changed. Saved results preserved.")
    results = state["results"]
    for job, row in results.items():
        if job not in jobs or row["answer"] not in (*CHOICES, *BAD):
            raise ValueError("Invalid checkpoint")
    if session is None or len(results) == len(jobs):
        return state
    tags = session.get(URL.replace("/chat", "/tags"), timeout=10, allow_redirects=False)
    if tags.status_code != 200:
        raise ValueError("Cannot read installed models")
    model_id = next((m.get("digest") for m in tags.json()["models"]
                     if model in (m.get("name"), m.get("model"))), None)
    if not model_id or state.setdefault("model_id", model_id) != model_id:
        raise ValueError("Missing or changed local model")
    print(f"Saved: {len(results)}/{len(jobs)}. One unscored warm-up.", flush=True)
    call(session, "control", make_body(model, "control", "The novel is called Harbour."))
    for job, body in jobs.items():
        if job in results:
            continue
        results[job] = call(session, job.split("-", 1)[1], body)
        save(path, state)
        print(f"{len(results):2}/{len(jobs)} {job} {results[job]['answer']}", flush=True)
    return state


def report(state):
    results = state["results"]
    if len(results) != len(ARMS) * len(CASES):
        print("Partial run. Saved:", len(results), "Resume with python -m src.inference_lab")
        return
    print("Model:", state["model"], state["model_id"][:12])
    print("ID expected |", *ARMS, "rule")
    answers = {}
    for i, (text, expected) in enumerate(CASES, 1):
        values = [results[f"{i:02}-{a}"]["answer"] for a in ARMS] + [rule(text)]
        print(f"{i:02} {expected} |", *values)
        answers[i] = values
    print("Hits by class: confirmed / unknown / contradicted (3 each)")
    for j, arm in enumerate((*ARMS, "rule")):
        pairs = [(y, answers[i][j]) for i, (_, y) in enumerate(CASES, 1)]
        hits = [sum(y == p == label for y, p in pairs) for label in CHOICES]
        bad = [sum(p == flag for _, p in pairs) for flag in BAD]
        latency = "-"
        if arm in ARMS:
            latency = f"{statistics.median(results[f'{i:02}-{arm}']['metrics']['wall_s'] for i in answers):.2f}"
        print(f"{arm:10} hits={sum(hits)}/9 by_class={hits} invalid={bad[0]} "
              f"truncated={bad[1]} median_s={latency}")
    print("Synthetic diagnostics only. Local inference fees: INR 0")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()
    model = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8-sig"))["llm"]["model"]
    path = ROOT / "data" / "experiments" / "inference_lab_v1.json"
    if not args.report:
        path.parent.mkdir(parents=True, exist_ok=True)
    with requests.Session() as session:
        session.trust_env = False
        report(run(path, model, None if args.report else session))


if __name__ == "__main__":
    try:
        main()
    except (KeyError, ValueError, OSError, requests.RequestException, yaml.YAMLError) as exc:
        raise SystemExit(f"Stopped: {exc}") from None
