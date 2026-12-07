"""Shared fixtures: an in-memory SQLite database built from migrations/, and 1001-shaped test data."""

from __future__ import annotations

import pathlib
import sqlite3
import string
from collections.abc import Iterator
from typing import Any

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
MIGRATIONS = sorted((ROOT / "migrations").glob("*.sql"))
BREAKPOINT = "--> statement-breakpoint"


def apply_migration(conn: sqlite3.Connection, path: pathlib.Path) -> None:
    """Run one drizzle migration inside a transaction, as D1 does."""
    run_sql(conn, path.read_text().replace(BREAKPOINT, ""))


def run_sql(conn: sqlite3.Connection, sql: str) -> None:
    """Run a script as one transaction, the way `wrangler d1 execute --file` does: any error undoes all of it."""
    try:
        conn.executescript("BEGIN;\n" + sql + "\nCOMMIT;")
    except sqlite3.Error:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:", isolation_level=None)  # autocommit: run_sql manages the transactions
    conn.execute("PRAGMA foreign_keys = ON")  # D1 always enforces foreign keys
    return conn


@pytest.fixture
def bare_db() -> Iterator[sqlite3.Connection]:
    """An empty database, for tests that apply the migrations themselves."""
    conn = connect()
    yield conn
    conn.close()


@pytest.fixture
def db(bare_db: sqlite3.Connection) -> sqlite3.Connection:
    """A database with every migration applied, as D1 has it."""
    for path in MIGRATIONS:
        apply_migration(bare_db, path)
    return bare_db


def spotify_id(n: int, prefix: str = "s") -> str:
    """A 22-character id, unique per (n, prefix)."""
    digits = string.digits + string.ascii_letters
    tail = ""
    while True:
        n, r = divmod(n, len(digits))
        tail = digits[r] + tail
        if not n:
            break
    return (prefix + "0" * 22)[: 22 - len(tail)] + tail


def album(n: int, **overrides: Any) -> dict[str, Any]:
    """A 1001 stats-pool album, shaped like the real API's."""
    sid = spotify_id(n)
    a: dict[str, Any] = {
        "id": sid,
        "spotifyId": sid,
        "name": f"Album {n}",
        "artist": f"Artist {n}",
        "releaseDate": "1977",
        "genres": ["rock"],
        "styles": ["soft-rock"],
        "images": [
            {"height": 300, "url": f"https://i.scdn.co/image/{n}-300", "width": 300},
            {"height": 640, "url": f"https://i.scdn.co/image/{n}-640", "width": 640},
        ],
        "votes": 100 + n,
        "averageRating": 3.5,
        "controversialScore": 0.8,
        "globalReviewsUrl": f"https://1001albumsgenerator.com/albums/{sid}/album-{n}",
    }
    a.update(overrides)
    return a


def history_entry(album_: dict[str, Any], rating: Any, generated_at: str = "2024-03-11T04:15:13.965Z") -> dict:
    """A 1001 project-history entry for an album."""
    return {
        "album": {"spotifyId": album_["spotifyId"], "name": album_["name"]},
        "rating": rating,
        "generatedAt": generated_at,
    }
