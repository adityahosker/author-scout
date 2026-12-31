"""All database-specific setup lives here."""
import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[2]


def build_engine(url: str | None = None) -> Engine:
    """Explicit URLs let tests use a temporary database without reading .env."""
    if url is None:
        load_dotenv(ROOT / ".env")
        url = os.getenv("DATABASE_URL", "").strip()
        if not url:
            raise ValueError("Set DATABASE_URL=sqlite:///data/authors.db in .env")
    target = make_url(url)
    sqlite = target.get_backend_name() == "sqlite"
    if sqlite and target.database not in (None, "", ":memory:"):
        # Anchor relative paths to the project even if launched elsewhere.
        path = (ROOT / target.database).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        target = target.set(database=str(path))
    engine = create_engine(target)

    if sqlite:
        @event.listens_for(engine, "connect")
        def enable_foreign_keys(connection, _):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()
    return engine


def session_factory(engine: Engine):
    """Use 'with factory.begin() as session:' to commit or roll back a unit of work."""
    return sessionmaker(bind=engine, expire_on_commit=False)
