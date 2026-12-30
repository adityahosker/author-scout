"""Author Scout 2C.2. Run from the project root: python src/openlibrary.py

Read in order: select_sample -> enrich_author -> Client.get -> main.
This pilot never writes to the discovery file or sends outreach.
"""
import hashlib
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlencode

import requests
import yaml
from dotenv import load_dotenv
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ROOT = Path(__file__).resolve().parent.parent
METRICS = ("ratings_count", "ratings_average", "want_to_read_count",
           "already_read_count", "currently_reading_count", "readinglog_count")


def select_sample(authors, config):
    """One linked and one unlinked author per market. Prefer our known examples."""
    sample = []
    for market in config["markets"].values():
        for linked, preferred in [(True, "Q3118678"), (False, "Q110397426")]:
            pool = [a for a in authors if a["market"] == market["country"]
                    and len(a["open_library_ids"]) == int(linked)]
            if not pool:
                raise ValueError(f"No eligible sample for {market['country']}, linked={linked}")
            sample.append(min(pool, key=lambda a: (a["wikidata_id"] != preferred,
                                                   a["wikidata_id"])))
    return sample


def save_json(path, data):
    """Replace a complete file instead of appending duplicate rows."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def shortlist(data):
    """Keep only professional fields. Multiple results can refer to one person."""
    if not isinstance(data.get("docs"), list):
        raise ValueError("Missing author search docs")
    results = {}
    for doc in data["docs"][:5]:
        key = (doc.get("key") or "").split("/")[-1]
        if re.fullmatch(r"OL[0-9]+A", key):
            results[key] = {"id": key, "name": doc.get("name"),
                            "top_work": doc.get("top_work"),
                            "metrics": {k: doc.get(k) for k in METRICS}}
    return list(results.values())


def profile(data):
    if not data.get("key"):
        raise ValueError("Missing author profile key")
    return {"id": data["key"].split("/")[-1], "name": data.get("name"),
            "qid": (data.get("remote_ids") or {}).get("wikidata")}


def works(data):
    if not isinstance(data.get("entries"), list):
        raise ValueError("Missing work entries")
    sample = {}
    for entry in data["entries"][:5]:
        key = entry.get("key") or ""
        if re.fullmatch(r"/works/OL[0-9]+W", key):
            sample[key] = {
                "title": entry.get("title"),
                "source_url": "https://openlibrary.org" + key,
                "first_publish_date": entry.get("first_publish_date"),
                "subjects": (entry.get("subjects") or [])[:5],
            }
    return {"catalogued_work_count": data.get("size"), "works": list(sample.values())}


class Client:
    """Reuse one HTTP session and keep a count of logical requests and cache hits."""

    def __init__(self, config):
        self.config = config
        self.api = config["api"]
        self.base = self.api["openlibrary_base_url"].rstrip("/")
        self.hits = self.fetches = 0
        email = os.getenv("API_CONTACT_EMAIL", "").strip()
        if not email or email == "your_email@example.com":
            raise ValueError("Set API_CONTACT_EMAIL in .env")
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": f"AuthorScout/{config['project']['version']} ({email})",
            "Accept": "application/json",
        })
        retry = Retry(total=self.api["max_retries"], backoff_factor=2,
                      status_forcelist=(500, 502, 503, 504),
                      allowed_methods={"GET"}, respect_retry_after_header=True,
                      raise_on_status=False)
        self.session.mount("https://", HTTPAdapter(max_retries=retry))

    def get(self, path, extract, **params):
        """Cache only selected fields. A failed request is never cached."""
        url = self.base + path
        key = "ol-v1:" + url + "?" + urlencode(sorted(params.items()))
        digest = hashlib.sha256(key.encode()).hexdigest()
        cache = ROOT / self.config["paths"]["cache"] / f"ol_{digest}.json"
        policy = self.config["cache"]
        if policy["enabled"] and cache.exists():
            age = time.time() - cache.stat().st_mtime
            if age < policy["expiry_hours"] * 3600:
                try:
                    value = json.loads(cache.read_text(encoding="utf-8"))
                    self.hits += 1
                    return value
                except (ValueError, UnicodeError):
                    print("Unreadable cache. Fetching again.")

        time.sleep(max(1, self.api["request_delay_seconds"]))
        self.fetches += 1
        response = self.session.get(url, params=params, timeout=self.api["timeout_seconds"])
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Expected JSON object")
        value = extract(data)
        if policy["enabled"]:
            save_json(cache, value)
        return value


def enrich_author(author, client):
    """Preserve discovery fields. Only cross-linked identities get work evidence."""
    qid = author["wikidata_id"]
    ids = sorted(set(author["open_library_ids"]))
    name = author["author_name"]
    result = {**author, "identity_match_status": "unmatched", "candidates": [],
              "works": [], "catalogued_work_count": None, "engagement": None}
    if len(ids) > 1:
        result["identity_match_status"] = "ambiguous"
        return result

    # Search results supply potential identities and optional engagement metrics.
    # Only an exact ID can connect these metrics to a verified profile.
    params = {"q": name, "limit": 5}
    search_path = "/search/authors.json"
    result["search_url"] = client.base + search_path + "?" + urlencode(params)
    docs = client.get(search_path, shortlist, **params)
    result["candidates"] = [
        {"name": d["name"], "top_work": d["top_work"],
         "source_url": client.base + "/authors/" + d["id"]}
        for d in docs
    ]

    if ids:
        key = ids[0]
    else:
        # Normalising a name helps choose a profile to inspect, never proves identity.
        exact = [d for d in docs if (d["name"] or "").strip().casefold() == name.strip().casefold()]
        if len(exact) != 1:
            if docs:
                result["identity_match_status"] = "ambiguous" if len(docs) > 1 else "candidate_match"
            return result
        key = exact[0]["id"]

    if not re.fullmatch(r"OL[0-9]+A", key):
        raise ValueError("Invalid Open Library author ID")
    path = "/authors/" + key
    record = client.get(path + ".json", profile)
    result["profile_url"] = client.base + path
    result["reverse_wikidata_id"] = record["qid"]
    if record["id"] != key or (record["qid"] and record["qid"] != qid):
        result["identity_match_status"] = "conflicting_id"
    elif not record["qid"]:
        result["identity_match_status"] = "direct_id_only" if ids else "candidate_match"
    else:
        result["identity_match_status"] = "verified_cross_id"
        result["verified_open_library_id"] = key
        result["works_url"] = client.base + path + "/works.json?limit=5"
        result.update(client.get(path + "/works.json", works, limit=5))
        result["engagement"] = next((d["metrics"] for d in docs if d["id"] == key), None)
    return result


def main():
    load_dotenv(ROOT / ".env")
    config = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8-sig"))
    folder = ROOT / config["paths"]["processed"]
    authors = json.loads((folder / "discovered_authors.json").read_text(encoding="utf-8-sig"))
    sample = select_sample(authors, config)
    client = Client(config)
    rows = []
    try:
        for author in sample:
            row = enrich_author(author, client)
            rows.append(row)
            ratings = (row["engagement"] or {}).get("ratings_count")
            print(row["market"], row["wikidata_id"], row["author_name"],
                  row["identity_match_status"], f"sample={len(row['works'])}",
                  f"catalogue={row['catalogued_work_count']}", f"ratings={ratings}", sep=" | ")
    except requests.HTTPError as error:
        response = error.response
        print("HTTP", response.status_code, "Retry-After:", response.headers.get("Retry-After"))
        raise SystemExit("Pilot stopped. Previous output unchanged. Check the failed request.") from error
    except (requests.RequestException, ValueError, OSError) as error:
        raise SystemExit(f"Pilot stopped at {author['wikidata_id']}: {error}") from error
    finally:
        client.session.close()
        print(f"Network lookups={client.fetches} | Cache hits={client.hits}")

    if len({r["wikidata_id"] for r in rows}) != len(rows):
        raise SystemExit("Repeated sample ID. Check discovery input.")
    output = folder / "openlibrary_pilot.json"
    save_json(output, rows)
    print(f"Saved {len(rows)} rows to {output}")


if __name__ == "__main__":
    main()
