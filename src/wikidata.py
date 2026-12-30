import hashlib
import json
import logging
import os
import time

from pathlib import Path
from string import Template

import requests

from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


# Project paths
ROOT_DIR = Path(__file__).resolve().parent.parent

QUERY_PATH = (
    ROOT_DIR / "src" / "queries" / "discovery.sparql"
)

# Module logger
logger = logging.getLogger(__name__)


def build_query(market: dict, config: dict) -> str:
    """Generate a market-specific SPARQL query."""

    template_text = QUERY_PATH.read_text(
        encoding="utf-8"
    )

    template = Template(template_text)

    query = template.substitute(
        country_id=market["country_id"],
        language_id=market["language_id"],
        label_language=market["label_language"],
        human_id=config["discovery"]["human_id"],
        novelist_id=config["discovery"]["novelist_id"],
        limit=config["discovery"]["authors_per_market"]
    )

    return query


def get_cache_path(
    query: str,
    config: dict
) -> Path:
    """Generate a unique cache filename."""

    endpoint = config["api"]["wikidata_endpoint"]

    cache_key = endpoint + "\n" + query

    query_hash = hashlib.sha256(
        cache_key.encode("utf-8")
    ).hexdigest()

    cache_directory = ROOT_DIR / config["paths"]["cache"]

    return cache_directory / f"wikidata_{query_hash}.json"


def load_cache(
    cache_path: Path,
    expiry_hours: int
) -> dict | None:
    """Return cached data when available and fresh."""

    if not cache_path.exists():
        return None

    file_age_seconds = (
        time.time() - cache_path.stat().st_mtime
    )

    expiry_seconds = expiry_hours * 3600

    if file_age_seconds >= expiry_seconds:
        return None

    try:
        with cache_path.open(
            "r",
            encoding="utf-8"
        ) as file:
            data = json.load(file)

        if not isinstance(data["results"]["bindings"], list):
            return None

        return data

    except (json.JSONDecodeError, KeyError, TypeError):
        logger.warning("Invalid cache file. Fetching again.")
        return None


def save_json(data: dict | list, path: Path) -> None:
    """Write JSON safely using a temporary file."""

    path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    temporary_path = path.with_suffix(".tmp")

    with temporary_path.open(
        "w",
        encoding="utf-8"
    ) as file:

        json.dump(
            data,
            file,
            ensure_ascii=False,
            indent=2
        )

    temporary_path.replace(path)


def fetch_wikidata(
    query: str,
    config: dict
) -> dict:
    """Fetch a SPARQL result from Wikidata."""

    cache_path = get_cache_path(query, config)

    cache_enabled = config["cache"]["enabled"]

    # Check local cache first
    if cache_enabled:

        cached_data = load_cache(
            cache_path,
            config["cache"]["expiry_hours"]
        )

        if cached_data is not None:
            logger.info("CACHE HIT - Reusing saved response")
            return cached_data

    logger.info("CACHE MISS - Requesting Wikidata")

    # Read developer contact from .env
    email = os.getenv("API_CONTACT_EMAIL", "").strip()

    if not email or email == "your_email@example.com":
        raise ValueError(
            "Set API_CONTACT_EMAIL in your .env file."
        )

    version = config["project"]["version"]

    headers = {
        "User-Agent": (
            f"AuthorScout/{version} ({email}) "
            f"python-requests/{requests.__version__}"
        ),
        "Accept": "application/sparql-results+json"
    }

    # Retry temporary server and network failures
    retry_policy = Retry(
        total=config["api"]["max_retries"],
        backoff_factor=2,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=frozenset(["GET"]),
        respect_retry_after_header=True
    )

    adapter = HTTPAdapter(max_retries=retry_policy)

    with requests.Session() as session:

        session.mount("https://", adapter)

        time.sleep(
            config["api"]["request_delay_seconds"]
        )

        response = session.get(
            config["api"]["wikidata_endpoint"],
            params={"query": query},
            headers=headers,
            timeout=config["api"]["timeout_seconds"]
        )

        response.raise_for_status()

        data = response.json()

    # Validate the response structure
    if not isinstance(
        data.get("results", {}).get("bindings"),
        list
    ):
        raise ValueError(
            "Unexpected Wikidata response structure."
        )

    if cache_enabled:
        save_json(data, cache_path)

    logger.info("API response received successfully")

    return data


def parse_authors(
    data: dict,
    market: dict
) -> list[dict]:
    """Convert Wikidata JSON into author records."""

    bindings = data["results"]["bindings"]

    authors = {}

    for row in bindings:

        author_url = row["author"]["value"]

        wikidata_id = author_url.rsplit("/", 1)[-1]

        author_name = row.get(
            "authorLabel", {}
        ).get("value", wikidata_id)

        open_library_id = row.get(
            "openLibraryID", {}
        ).get("value")

        language_evidence = row[
            "languageEvidence"
        ]["value"]

        # Create one record per Wikidata entity
        if wikidata_id not in authors:

            authors[wikidata_id] = {
                "wikidata_id": wikidata_id,
                "author_name": author_name,
                "market": market["country"],
                "target_language": market["language"],
                "locale": market["locale"],
                "language_evidence": language_evidence,
                "open_library_ids": [],
                "source": "Wikidata",
                "source_url": (
                    f"https://www.wikidata.org/wiki/"
                    f"{wikidata_id}"
                ),
                "status": "found"
            }

        # Preserve multiple unique Open Library IDs
        if open_library_id:

            identifiers = authors[
                wikidata_id
            ]["open_library_ids"]

            if open_library_id not in identifiers:
                identifiers.append(open_library_id)

    return list(authors.values())


def discover_authors(
    market_key: str,
    config: dict
) -> list[dict]:
    """Run author discovery for one market."""

    market = config["markets"][market_key]

    logger.info(
        "Starting discovery for %s",
        market["country"]
    )

    query = build_query(market, config)

    data = fetch_wikidata(query, config)

    # Preserve the original API response
    raw_path = (
        ROOT_DIR
        / config["paths"]["raw"]
        / f"wikidata_{market_key}.json"
    )

    save_json(data, raw_path)

    authors = parse_authors(data, market)

    logger.info(
        "%s - Retrieved %d unique authors",
        market["country"],
        len(authors)
    )

    return authors