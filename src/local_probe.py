"""Step 6B. Synthetic-only local benchmark. Run python -m src.local_probe."""
import json
import time
from pathlib import Path

import requests
import yaml

ROOT = Path(__file__).resolve().parents[1]
URL = "http://127.0.0.1:11434/api/chat"
MODELS = ("qwen3:1.7b", "qwen3:0.6b")
CHOICES = ["confirmed", "unknown", "contradicted"]
SCHEMA = {
    "type": "object",
    "properties": {"decision": {"type": "string", "enum": CHOICES}},
    "required": ["decision"],
    "additionalProperties": False,
}
SYSTEM = (
    "Decide whether the named novel was originally written in Spanish. "
    "Use only the supplied evidence. Return a JSON object with key decision. "
    "Use confirmed for original Spanish, contradicted for an explicit different "
    "original language, unknown when the original language is missing. "
    "A Spanish edition or an author's nationality alone cannot establish this."
)
ORIGINAL = "The publisher states that novel A was originally written in Spanish."
TRANSLATION = "Novel B was first written in English and later translated into Spanish."
SPARSE = "A Spanish edition of novel C is available. Its author lives in Mexico."
CASES = [
    ("A first", ORIGINAL, "confirmed"),
    ("A repeat", ORIGINAL, "confirmed"),
    ("B translation", TRANSLATION, "contradicted"),
    ("C sparse", SPARSE, "unknown"),
]


def payload(model, evidence):
    if model not in MODELS:
        raise ValueError("Choose a supported local model: " + ", ".join(MODELS))
    return {
        "model": model, "stream": False, "think": False, "format": SCHEMA,
        "keep_alive": "5m",
        "messages": [{"role": "system", "content": SYSTEM},
                     {"role": "user", "content": evidence}],
        "options": {"temperature": 0, "num_ctx": 2048, "num_predict": 64},
    }


def parse(reply):
    if not isinstance(reply, dict) or reply.get("done") is not True or reply.get("error"):
        raise ValueError("Incomplete Ollama response")
    if reply.get("done_reason") == "length":
        raise ValueError("Output truncated")
    message = reply.get("message")
    if not isinstance(message, dict) or not isinstance(message.get("content"), str):
        raise ValueError("Missing model output")
    obj = json.loads(message["content"])
    if not isinstance(obj, dict) or set(obj) != {"decision"} or obj["decision"] not in CHOICES:
        raise ValueError("Response does not match the decision schema")
    return obj["decision"]


def metrics(reply, elapsed):
    tokens = reply.get("eval_count")
    ns = reply.get("eval_duration")
    rate = round(tokens * 1e9 / ns, 2) if tokens is not None and ns and ns > 0 else None
    load = reply.get("load_duration")
    return {"wall_s": round(elapsed, 3), "load_s": None if load is None else round(load / 1e9, 3),
            "input_tokens": reply.get("prompt_eval_count"), "output_tokens": tokens,
            "generation_tokens_s": rate}


def run(model, session):
    answers = []
    for name, evidence, expected in CASES:
        print(f"Running {name} ...", flush=True)
        body = payload(model, evidence)
        start = time.perf_counter()
        response = session.post(URL, json=body, timeout=(5, 240), allow_redirects=False)
        elapsed = time.perf_counter() - start
        if response.status_code != 200:
            raise ValueError(f"Ollama HTTP {response.status_code}: {response.text[:250]}")
        reply = response.json()
        answer = parse(reply)
        answers.append(answer)
        print(f"  decision={answer} expected={expected} match={answer == expected}")
        print(" ", json.dumps(metrics(reply, elapsed)))
    print("Repeated decision agrees:", answers[0] == answers[1])
    hits = sum(answers[i] == CASES[i][2] for i in (0, 2, 3))
    print(f"Distinct synthetic cases matched: {hits}/3")
    print("Local API fees: INR 0")


def main():
    config = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8-sig"))
    model = (config.get("llm") or {}).get("model")
    print("Local model:", model)
    with requests.Session() as session:
        session.trust_env = False  # ignore environment proxies
        run(model, session)


if __name__ == "__main__":
    try:
        main()
    except requests.Timeout:
        raise SystemExit("Local timeout. Check ollama ps and available RAM.") from None
    except requests.ConnectionError:
        raise SystemExit("Open Ollama and check http://127.0.0.1:11434/api/version") from None
    except (ValueError, requests.RequestException, yaml.YAMLError, OSError) as exc:
        raise SystemExit(f"Probe stopped: {exc}") from None
