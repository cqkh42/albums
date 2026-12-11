"""sync_mercury.py: making D1's mercury list match data/mercury.json."""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest

import sync_mercury
from conftest import run_sql
from fetch_durations import Stop
from mercury import Entry

SCREAM = "3Kkocxhs4Ek537j67DFNd7"
SOUL = "6nbncGQ2UgjTW2cowOzvEW"
TEXAS = "1aaaaaaaaaaaaaaaaaaaaa"


def spotify(sid: str, name: str = "x", year: str = "1992") -> dict[str, Any]:
    return {
        "id": sid,
        "name": name,
        "release_date": f"{year}-05-01",
        "images": [{"url": f"https://i.scdn.co/image/{sid}", "width": 640, "height": 640}],
    }


def listed(db: sqlite3.Connection) -> list[tuple]:
    """(external_id, album id, title, spotify id, winner, wikipedia link) for each entry on the list."""
    return db.execute(
        "SELECT al.external_id, a.id, a.title, a.spotify_id, al.winner, a.wikipedia_url FROM albums a"
        " JOIN album_lists al ON al.album_id = a.id JOIN lists l ON l.id = al.list_id"
        " WHERE l.slug = 'mercury' ORDER BY al.external_id"
    ).fetchall()


def sync(db: sqlite3.Connection, entries: list[Entry], spotify_album=None) -> Any:
    rows = db.execute("SELECT id, spotify_id, title, artist FROM albums")
    albums = [dict(zip(("id", "spotifyId", "title", "artist"), r, strict=True)) for r in rows]
    mercury = "(SELECT id FROM lists WHERE slug = 'mercury')"
    on_list = dict(db.execute(f"SELECT external_id, album_id FROM album_lists WHERE list_id = {mercury}"))
    statements, counts = sync_mercury.plan(entries, albums, on_list, spotify_album)
    run_sql(db, "\n".join(statements))
    return counts


@pytest.fixture
def seeded(db: sqlite3.Connection) -> sqlite3.Connection:
    """Screamadelica already in D1 as a 1001 album."""
    run_sql(
        db,
        f"INSERT INTO albums (id, spotify_id, title, artist) VALUES (7, '{SCREAM}', 'Screamadelica', 'Primal Scream');"
        "INSERT INTO album_lists (album_id, list_id) SELECT 7, id FROM lists WHERE slug = '1001albums';",
    )
    return db


def test_loads_the_file_reusing_albums_and_fetching_only_new_ids(seeded: sqlite3.Connection) -> None:
    entries = [
        Entry(1992, "Primal Scream", "Screamadelica", True, "https://en.wikipedia.org/wiki/Screamadelica", SCREAM),
        Entry(1992, "Barry Adamson", "Soul Murder", False, None, SOUL),
        Entry(1993, "Stan Tracey", "Portraits Plus", False),
    ]
    asked: list[str] = []

    def fetch(sid: str) -> dict[str, Any]:
        asked.append(sid)
        return spotify(sid, "Soul Murder (Remastered)")

    sync(seeded, entries, fetch)
    assert asked == [SOUL]  # Screamadelica's id is already in D1
    rows = listed(seeded)
    assert [(r[0], r[2], r[3], r[4], r[5]) for r in rows] == [
        ("1992-barry-adamson-soul-murder", "Soul Murder", SOUL, 0, None),
        ("1992-primal-scream-screamadelica", "Screamadelica", SCREAM, 1, "https://en.wikipedia.org/wiki/Screamadelica"),
        ("1993-stan-tracey-portraits-plus", "Portraits Plus", None, 0, None),
    ]
    assert rows[1][1] == 7  # the 1001 album: one tile
    assert seeded.execute(f"SELECT year, covers FROM albums WHERE spotify_id = '{SOUL}'").fetchone()[0] == 1992

    # Run again: nothing to fetch, nothing changes.
    asked.clear()
    sync(seeded, entries, fetch)
    assert asked == [] and listed(seeded) == rows


def test_without_spotify_an_entry_with_a_new_id_waits(seeded: sqlite3.Connection) -> None:
    counts = sync(seeded, [Entry(1992, "Barry Adamson", "Soul Murder", False, None, SOUL)], None)
    assert listed(seeded) == [] and counts["waiting: needs the Spotify variables"] == 1


def test_an_id_added_to_the_file_goes_to_the_coverless_album_keeping_its_rating(db: sqlite3.Connection) -> None:
    e = Entry(2010, "Paul Weller", "Wake Up the Nation", False)
    sync(db, [e])
    (_, album, _, sid, _, _) = listed(db)[0]
    assert sid is None
    run_sql(
        db,
        f"INSERT INTO ratings (album_id, rating, favourite, rated_at) VALUES ({album}, 4, 0, '2026-01-01T00:00:00Z');",
    )

    sync(db, [Entry(2010, "Paul Weller", "Wake Up the Nation", False, None, "2N9WtsnBfmniGgGrUJpUUK")], spotify)
    assert [(r[1], r[3]) for r in listed(db)] == [(album, "2N9WtsnBfmniGgGrUJpUUK")]
    assert db.execute(f"SELECT covers FROM albums WHERE id = {album}").fetchone()[0].startswith('[{"url"')
    assert db.execute("SELECT count(*) FROM ratings").fetchone()[0] == 1


def test_an_id_already_in_d1_moves_the_entry_and_drops_the_old_album(seeded: sqlite3.Connection) -> None:
    sync(seeded, [Entry(1992, "Primal Scream", "Screamadelica (Live)", True)])  # no id, and the title differs
    old = listed(seeded)[0][1]
    assert old != 7

    sync(seeded, [Entry(1992, "Primal Scream", "Screamadelica (Live)", True, None, SCREAM)])
    assert [r[1] for r in listed(seeded)] == [7]
    assert seeded.execute(f"SELECT count(*) FROM albums WHERE id = {old}").fetchone()[0] == 0


def test_without_an_id_an_album_in_d1_is_reused_even_written_differently(db: sqlite3.Connection) -> None:
    run_sql(db, "INSERT INTO albums (id, spotify_id, title, artist) VALUES (5, 'forms1001', 'New Forms', 'Roni Size');")
    sync(db, [Entry(1997, "Roni Size & Reprazent", "New Forms", True)])
    assert [r[1] for r in listed(db)] == [5]


def test_without_an_id_another_artists_album_is_not_reused(db: sqlite3.Connection) -> None:
    run_sql(db, "INSERT INTO albums (id, spotify_id, title, artist) VALUES (5, 'moby', 'Play', 'Moby');")
    sync(db, [Entry(1995, "Joanna MacGregor", "Play", False)])
    assert [r[1] for r in listed(db)] != [5] and len(listed(db)) == 1


def test_an_entry_taken_out_of_the_file_leaves_the_list(seeded: sqlite3.Connection) -> None:
    sync(
        seeded,
        [
            Entry(1992, "Primal Scream", "Screamadelica", True, None, SCREAM),
            Entry(1993, "Stan Tracey", "Portraits Plus", False),
        ],
    )
    gone = next(r[1] for r in listed(seeded) if r[2] == "Portraits Plus")
    counts = sync(seeded, [Entry(1992, "Primal Scream", "Screamadelica", True, None, SCREAM)])
    assert [r[2] for r in listed(seeded)] == ["Screamadelica"] and counts["taken off the list"] == 1
    assert seeded.execute(f"SELECT count(*) FROM albums WHERE id = {gone}").fetchone()[0] == 0
    assert seeded.execute("SELECT count(*) FROM albums WHERE id = 7").fetchone()[0] == 1  # still on 1001


def test_winners_follow_the_file(seeded: sqlite3.Connection) -> None:
    sync(seeded, [Entry(1992, "Primal Scream", "Screamadelica", False, None, SCREAM)])
    sync(seeded, [Entry(1992, "Primal Scream", "Screamadelica", True, None, SCREAM)])
    assert listed(seeded)[0][4] == 1


def test_two_entries_never_share_an_album(seeded: sqlite3.Connection) -> None:
    counts = sync(
        seeded,
        [
            Entry(1992, "Primal Scream", "Screamadelica", True, None, SCREAM),
            Entry(1993, "Primal Scream", "Again", False, None, SCREAM),
        ],
    )
    assert len(listed(seeded)) == 1 and counts["skipped: its album is another entry's"] == 1


def test_a_spotify_id_spotify_does_not_know_is_skipped(db: sqlite3.Connection) -> None:
    counts = sync(db, [Entry(1992, "A", "B", False, None, SOUL)], lambda sid: spotify("someotherid0000000000x"))
    assert listed(db) == [] and counts["skipped: Spotify has no such album"] == 1


def test_saves_what_it_has_when_spotify_stops(db: sqlite3.Connection) -> None:
    def fetch(sid: str) -> dict[str, Any]:
        if sid == TEXAS:
            raise Stop("429")
        return spotify(sid)

    sync(db, [Entry(1992, "A", "One", False, None, SOUL), Entry(2024, "B", "Two", False, None, TEXAS)], fetch)
    assert [r[2] for r in listed(db)] == ["One"]


def test_reset_clears_the_list_and_the_albums_only_it_held(db: sqlite3.Connection) -> None:
    run_sql(
        db,
        "INSERT INTO albums (id, spotify_id, title, artist) VALUES"
        " (1, 'both', 'Dummy', 'Portishead'), (2, 'only', 'Connected', 'Stereo MCs'),"
        " (3, 'rated', 'Rated', 'A'), (4, 'imported', 'Imported', 'B');"
        "INSERT INTO album_lists (album_id, list_id) SELECT 1, id FROM lists WHERE slug = '1001albums';"
        "INSERT INTO album_lists (album_id, list_id, external_id, year, winner)"
        " SELECT a.id, l.id, 'k' || a.id, 1995, 0 FROM albums a, lists l WHERE l.slug = 'mercury';"
        "INSERT INTO ratings (album_id, rating, favourite, rated_at) VALUES (3, 4, 0, '2026-01-01T00:00:00Z');"
        "INSERT INTO rating_imports (album_id) VALUES (4);",
    )
    run_sql(db, "\n".join(sync_mercury.reset_sql()))
    assert listed(db) == []
    assert [r[0] for r in db.execute("SELECT id FROM albums ORDER BY id")] == [1, 3, 4]
    assert db.execute("SELECT count(*) FROM album_lists").fetchone()[0] == 1  # Dummy, on 1001
