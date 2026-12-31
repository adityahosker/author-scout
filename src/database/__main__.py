"""Run from the repository root with python -m src.database."""
from sqlalchemy import func, inspect, select
from .connection import build_engine
from .models import Base


def main():
    engine = build_engine()
    try:
        if engine.dialect.name != "sqlite" or engine.url.database in (None, "", ":memory:"):
            raise SystemExit("Step 4A expects a file-backed SQLite URL. Check DATABASE_URL.")
        Base.metadata.create_all(engine)
        print("SQLite file:", engine.url.database)
        with engine.connect() as conn:
            enabled = conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one()
            print("Foreign keys:", enabled)
            if enabled != 1:
                raise RuntimeError("Foreign keys are disabled.")
            inspector = inspect(conn)
            for table in Base.metadata.sorted_tables:
                columns = {col["name"] for col in inspector.get_columns(table.name)}
                if columns != set(table.columns.keys()):
                    raise RuntimeError(f"Existing schema differs in {table.name}. Do not delete the file.")
                count = conn.scalar(select(func.count()).select_from(table))
                print(f"{table.name}: {count} rows")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
