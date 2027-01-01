"""Copy a verified VIH SQLite snapshot into a dedicated PostgreSQL database."""

import argparse
import sqlite3
from pathlib import Path

from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import SQLAlchemyError

from database import Base, Delivery, Post, Tweet, create_database_engine


def import_snapshot(snapshot: Path, target) -> dict[str, int]:
    if target.dialect.name != "postgresql":
        raise ValueError("The migration destination must be PostgreSQL")
    source_uri = snapshot.resolve(strict=True).as_uri() + "?mode=ro"
    source = create_engine("sqlite://", creator=lambda: sqlite3.connect(source_uri, uri=True))
    tables = (Tweet.__table__, Post.__table__, Delivery.__table__)
    try:
        with source.connect() as source_db, target.begin() as target_db:
            source_db.exec_driver_sql("BEGIN")
            if source_db.exec_driver_sql("PRAGMA quick_check").all() != [("ok",)]:
                raise ValueError("Invalid SQLite snapshot")
            Base.metadata.create_all(target_db)
            target_db.exec_driver_sql("LOCK TABLE tweets, posts, feed_delivery IN ACCESS EXCLUSIVE MODE")

            def read_rows(connection):
                return {
                    table.name: {
                        row[0]: dict(row._mapping)
                        for row in connection.execute(select(table))
                    }
                    for table in tables
                }

            expected = read_rows(source_db)
            existing = read_rows(target_db)
            counts = {table: len(rows) for table, rows in expected.items()}
            if any(existing.values()):
                if existing != expected:
                    raise ValueError("The PostgreSQL destination contains different data")
                return counts

            for table in tables:
                rows = list(expected[table.name].values())
                if rows:
                    target_db.execute(table.insert(), rows)
            if read_rows(target_db) != expected:
                raise ValueError("The PostgreSQL copy differed from the SQLite snapshot")

            next_id = max(expected["feed_delivery"], default=0) + 1
            target_db.execute(text(
                "SELECT setval(pg_get_serial_sequence('feed_delivery', 'id'), "
                ":next_id, false)"
            ), {"next_id": next_id})
            return counts
    finally:
        source.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    try:
        target = create_database_engine()
        try:
            counts = import_snapshot(args.snapshot, target)
        finally:
            target.dispose()
    except (SQLAlchemyError, OSError) as exc:
        raise SystemExit(f"Feed snapshot migration failed ({type(exc).__name__})") from None
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    print("Verified PostgreSQL import: " + ", ".join(f"{table}={count}" for table, count in counts.items()))


if __name__ == "__main__":
    main()
