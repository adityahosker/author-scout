from pathlib import Path
import sys

import yaml
from dotenv import load_dotenv


# Find the project's root directory
ROOT_DIR = Path(__file__).resolve().parent.parent

# Define the configuration file location
CONFIG_PATH = ROOT_DIR / "config.yaml"


def load_config() -> dict:
    """Load project settings from the YAML file."""

    with CONFIG_PATH.open("r", encoding="utf-8") as file:
        config = yaml.safe_load(file)

    if not isinstance(config, dict):
        raise ValueError("Configuration must contain a YAML mapping.")

    return config


def create_directories(config: dict) -> None:
    """Create required data folders if they do not exist."""

    for folder in ["raw", "processed", "cache"]:
        directory = ROOT_DIR / config["paths"][folder]

        directory.mkdir(parents=True, exist_ok=True)


def main() -> None:
    """Run the Author Scout pipeline."""

    # Load private environment variables
    load_dotenv(ROOT_DIR / ".env")

    # Read project configuration
    config = load_config()

    # Ensure required directories exist
    create_directories(config)

    # Display project details
    print("=" * 50)
    print(config["project"]["name"])
    print("=" * 50)

    print(f"Version: {config['project']['version']}")
    print(f"Python: {sys.version.split()[0]}")
    print(f"Project root: {ROOT_DIR}")

    print("\nTarget Markets")
    print("-" * 50)

    for market in config["markets"].values():
        country = market["country"]
        language = market["language"]
        locale = market["locale"]

        print(f"{country} | {language} | {locale}")

    # Calculate the discovery target
    number_of_markets = len(config["markets"])
    authors_per_market = config["discovery"]["authors_per_market"]

    total_target = number_of_markets * authors_per_market

    print("\nDiscovery Settings")
    print("-" * 50)

    print(f"Total markets: {number_of_markets}")
    print(f"Authors per market: {authors_per_market}")
    print(f"Total target authors: {total_target}")

    print("\nOutreach Settings")
    print("-" * 50)

    print(
        f"Automatic sending: "
        f"{config['outreach']['automatic_sending']}"
    )

    print(
        f"Human approval required: "
        f"{config['outreach']['human_approval_required']}"
    )

    print("\nProject setup completed successfully.")


if __name__ == "__main__":
    main()