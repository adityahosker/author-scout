import json
import os
import time

from pathlib import Path

import requests
import yaml

from dotenv import load_dotenv


# Project root
ROOT_DIR = Path(__file__).resolve().parent.parent

# Load environment variables
load_dotenv(ROOT_DIR / ".env")


def load_config() -> dict:
    """Read the central project configuration."""

    config_path = ROOT_DIR / "config.yaml"

    with config_path.open(
        "r",
        encoding="utf-8"
    ) as file:

        return yaml.safe_load(file)


def get_headers(config: dict) -> dict:
    """Create identifying HTTP headers."""

    email = os.getenv("API_CONTACT_EMAIL", "").strip()

    if not email or email == "your_email@example.com":
        raise ValueError(
            "Set API_CONTACT_EMAIL in your .env file."
        )

    version = config["project"]["version"]

    return {
        "User-Agent": (
            f"AuthorScout/{version} "
            f"({email})"
        ),
        "Accept": "application/json"
    }


def fetch_json(
    endpoint: str,
    config: dict,
    params: dict | None = None
) -> dict:
    """Make one small Open Library API request."""

    base_url = config["api"]["openlibrary_base_url"]

    url = f"{base_url}{endpoint}"

    headers = get_headers(config)

    # Respect the API request delay
    time.sleep(
        config["api"]["request_delay_seconds"]
    )

    response = requests.get(
        url,
        headers=headers,
        params=params,
        timeout=config["api"]["timeout_seconds"]
    )

    print(f"HTTP status: {response.status_code}")

    response.raise_for_status()

    data = response.json()

    if not isinstance(data, dict):
        raise ValueError(
            "Expected a JSON object from Open Library."
        )

    return data


def explore_author(
    author_id: str,
    config: dict
) -> dict:
    """Retrieve selected author information."""

    print("\n" + "=" * 60)
    print("EXPERIMENT 1 - AUTHOR PROFILE")
    print("=" * 60)

    endpoint = f"/authors/{author_id}.json"

    data = fetch_json(endpoint, config)

    print("\nAvailable response fields:")
    print(sorted(data.keys()))

    remote_ids = data.get("remote_ids") or {}

    if not isinstance(remote_ids, dict):
        remote_ids = {}

    author = {
        "name": data.get("name"),
        "key": data.get("key"),
        "wikidata_id": remote_ids.get("wikidata"),
        "source_url": (
            f"https://openlibrary.org/authors/{author_id}"
        )
    }

    print("\nSelected author information:")

    print(
        json.dumps(
            author,
            indent=2,
            ensure_ascii=False
        )
    )

    return author


def explore_works(
    author_id: str,
    config: dict
) -> dict:
    """Retrieve a small sample of catalogue works."""

    print("\n" + "=" * 60)
    print("EXPERIMENT 2 - AUTHOR WORKS")
    print("=" * 60)

    endpoint = f"/authors/{author_id}/works.json"

    params = {
        "limit": 5
    }

    data = fetch_json(
        endpoint,
        config,
        params
    )

    print("\nAvailable response fields:")
    print(sorted(data.keys()))

    entries = data.get("entries", [])

    if not isinstance(entries, list):
        raise ValueError("Unexpected works response.")

    print(f"\nReported work count: {data.get('size')}")

    print(f"Works returned: {len(entries)}")

    if entries:
        print("\nAvailable fields in first work:")
        print(sorted(entries[0].keys()))

    works = []

    for index, entry in enumerate(entries, start=1):

        work_key = entry.get("key")

        subjects = entry.get("subjects") or []

        if not isinstance(subjects, list):
            subjects = []

        work = {
            "title": entry.get("title"),
            "work_key": work_key,
            "first_publish_date": entry.get(
                "first_publish_date"
            ),
            "subjects": subjects[:5],
            "source_url": (
                f"https://openlibrary.org{work_key}"
                if work_key else None
            )
        }

        works.append(work)

        print(f"\nWork {index}")

        print(
            json.dumps(
                work,
                indent=2,
                ensure_ascii=False
            )
        )

    return {
        "reported_work_count": data.get("size"),
        "sample_size": len(works),
        "sample_works": works
    }


def search_author(
    author_name: str,
    config: dict
) -> list[dict]:
    """Search for potential author identity matches."""

    print("\n" + "=" * 60)
    print("EXPERIMENT 3 - AUTHOR NAME SEARCH")
    print("=" * 60)

    endpoint = "/search/authors.json"

    params = {
        "q": author_name,
        "limit": 5
    }

    data = fetch_json(
        endpoint,
        config,
        params
    )

    print("\nAvailable response fields:")
    print(sorted(data.keys()))

    documents = data.get("docs", [])

    if not isinstance(documents, list):
        raise ValueError("Unexpected author search response.")

    total_found = data.get(
        "numFound",
        data.get("num_found")
    )

    print(f"\nSearch term: {author_name}")

    print(f"Reported matches: {total_found}")

    print(f"Records returned: {len(documents)}")

    if documents:
        print("\nAvailable fields in first match:")
        print(sorted(documents[0].keys()))

    candidates = []

    for document in documents[:5]:

        key = document.get("key")

        author_id = (
            key.rsplit("/", 1)[-1]
            if key else None
        )

        candidate = {
            "name": document.get("name"),
            "open_library_id": author_id,
            "work_count": document.get("work_count"),
            "top_work": document.get("top_work"),
            "match_status": "unverified",
            "source_url": (
                f"https://openlibrary.org/authors/{author_id}"
                if author_id else None
            )
        }

        candidates.append(candidate)

    print("\nPotential author matches:")

    print(
        json.dumps(
            candidates,
            indent=2,
            ensure_ascii=False
        )
    )

    return candidates


def main() -> None:
    """Run the three Open Library experiments."""

    config = load_config()

    print("=" * 60)
    print("AUTHOR SCOUT - OPEN LIBRARY EXPLORATION")
    print("=" * 60)

    # Authors from our discovery dataset
    author_id = "OL6473594A"

    search_name = "Vicente Alfonso"

    author = explore_author(
        author_id,
        config
    )

    works = explore_works(
        author_id,
        config
    )

    candidates = search_author(
        search_name,
        config
    )

    results = {
        "author_profile": author,
        "works": works,
        "search_term": search_name,
        "search_candidates": candidates
    }

    output_path = (
        ROOT_DIR
        / config["paths"]["raw"]
        / "openlibrary_experiment.json"
    )

    output_path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    with output_path.open(
        "w",
        encoding="utf-8"
    ) as file:

        json.dump(
            results,
            file,
            ensure_ascii=False,
            indent=2
        )

    print("\n" + "=" * 60)
    print("EXPERIMENT COMPLETED")
    print("=" * 60)

    print(f"Results saved to: {output_path}")


if __name__ == "__main__":

    try:
        main()

    except requests.HTTPError as error:

        response = error.response

        print(f"\nHTTP error: {response.status_code}")

        if response.status_code == 429:
            print(
                "Rate limit reached. Retry-After:",
                response.headers.get("Retry-After")
            )

        raise SystemExit(1)

    except (
        requests.RequestException,
        ValueError,
        OSError
    ) as error:

        print(f"\nExperiment failed: {error}")

        raise SystemExit(1)