"""Run from the project root: python -m src.database.import_leads"""
import json

import yaml
from sqlalchemy import inspect
from sqlalchemy.exc import SQLAlchemyError

from .connection import ROOT, build_engine, session_factory
from .models import Base
from .repositories import counts, import_leads, market_counts


def main():
    config = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8-sig"))
    path = ROOT / config["paths"]["processed"] / "authors_clean.json"
    leads = json.loads(path.read_text(encoding="utf-8-sig"))
    print("Source:", path)
    return persist_leads(leads, config)


def persist_leads(leads, config):
    """Shared transaction for the pipeline and standalone JSON import."""
    locales = {m["country"]: m["locale"] for m in config["markets"].values()}
    engine = build_engine()
    try:
        if engine.dialect.name != "sqlite" or engine.url.database in (None, "", ":memory:"):
            raise ValueError("Import expects file-backed SQLite")
        print("SQLite:", engine.url.database)
        if set(Base.metadata.tables) - set(inspect(engine).get_table_names()):
            raise ValueError("Missing tables. Run python -m src.database first")
        factory = session_factory(engine)
        # One transaction for the entire batch. Any exception rolls it back.
        with factory.begin() as session:
            before = counts(session)
            stats = import_leads(session, leads, market_locales=locales)
            after = counts(session)
            markets = market_counts(session)
        print("COMMITTED")
        print("Before:", before)
        print("Changes:", stats)
        print("After:", after)
        print("Markets:", markets)
        return stats
    finally:
        engine.dispose()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, TypeError, KeyError, OSError) as exc:
        raise SystemExit(f"Import stopped: {exc}") from None
    except SQLAlchemyError as exc:
        # Keep SQL bind parameters (including author records) out of logs.
        raise SystemExit(f"Database error: {type(exc).__name__}. Check schema and database access.") from None
