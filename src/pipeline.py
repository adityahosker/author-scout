import logging
import time

from pathlib import Path

import requests
import yaml

from dotenv import load_dotenv

from wikidata import discover_authors, save_json


ROOT_DIR = Path(__file__).resolve().parent.parent

CONFIG_PATH = ROOT_DIR / "config.yaml"


# Configure application logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    datefmt="%H:%M:%S"
)


logger = logging.getLogger(__name__)


def load_config() -> dict:
    """Read project configuration."""

    with CONFIG_PATH.open(
        "r",
        encoding="utf-8"
    ) as file:

        config = yaml.safe_load(file)

    if not isinstance(config, dict):
        raise ValueError(
            "Configuration must contain a YAML mapping."
        )

    return config


def create_directories(config: dict) -> None:
    """Create required data directories."""

    for folder in ["raw", "processed", "cache"]:

        directory = ROOT_DIR / config["paths"][folder]

        directory.mkdir(
            parents=True,
            exist_ok=True
        )


def main() -> None:
    """Run Author Scout discovery pipeline."""

    start_time = time.perf_counter()

    load_dotenv(ROOT_DIR / ".env")

    config = load_config()

    create_directories(config)

    print("=" * 60)
    print("AUTHOR SCOUT - DISCOVERY PIPELINE")
    print("=" * 60)

    all_authors = []

    market_summary = {}

    failed_markets = []

    # Discover authors for every configured market
    for market_key, market in config["markets"].items():

        try:

            authors = discover_authors(
                market_key,
                config
            )

            all_authors.extend(authors)

            confirmed = sum(
                author["language_evidence"]
                == "writing_confirmed"
                for author in authors
            )

            linked = sum(
                bool(author["open_library_ids"])
                for author in authors
            )

            market_summary[market["country"]] = {
                "total": len(authors),
                "confirmed": confirmed,
                "needs_verification": len(authors) - confirmed,
                "open_library": linked
            }

        except (
            requests.RequestException,
            ValueError,
            KeyError,
            OSError
        ) as error:

            failed_markets.append(market["country"])

            logger.error(
                "%s failed: %s",
                market["country"],
                error
            )

    # Count distinct authors across all markets
    unique_ids = {
        author["wikidata_id"]
        for author in all_authors
    }

    # Display summary
    print("\n" + "=" * 60)
    print("DISCOVERY SUMMARY")
    print("=" * 60)

    for country, stats in market_summary.items():

        print(f"\n{country}")

        print(f"  Authors found       : {stats['total']}")

        print(f"  Writing confirmed   : {stats['confirmed']}")

        print(
            f"  Needs verification  : "
            f"{stats['needs_verification']}"
        )

        print(
            f"  Open Library linked : "
            f"{stats['open_library']}"
        )

    print("\n" + "-" * 60)

    print(f"Total market records  : {len(all_authors)}")

    print(f"Unique Wikidata IDs   : {len(unique_ids)}")

    print(
        f"Cross-market repeats  : "
        f"{len(all_authors) - len(unique_ids)}"
    )

    # Avoid replacing a successful dataset with partial results
    if failed_markets:

        print(f"Failed markets: {', '.join(failed_markets)}")

        print("Combined dataset was not updated.")

        raise SystemExit(1)

    if not all_authors:
        raise SystemExit(
            "No authors returned. Check discovery queries."
        )

    # Save parsed author records
    output_path = (
        ROOT_DIR
        / config["paths"]["processed"]
        / "discovered_authors.json"
    )

    save_json(all_authors, output_path)

    elapsed_time = time.perf_counter() - start_time

    print(f"Execution time        : {elapsed_time:.2f} seconds")

    print(f"Output file           : {output_path}")

    print("\nDiscovery completed successfully.")

    print("=" * 60)


if __name__ == "__main__":
    main()