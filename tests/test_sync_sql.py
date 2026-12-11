"""sync_sql.py, and the link and duration SQL: run against a database built from migrations/."""

from __future__ import annotations

import json
import math
import sqlite3
from contextlib import closing
from typing import Any

import pytest

import sync_sql
from conftest import MIGRATIONS, album, apply_migration, history_entry, run_sql, spotify_id
from fetch_durations import durations_sql
from fetch_links import links_sql
from sync_sql import build, q


def sync(
    db: sqlite3.Connection,
    albums: list[dict[str, Any]],
    history: list[dict[str, Any]] | None = None,
) -> sync_sql.Sync:
    """Build both batches and run them in order, each as one transaction, as main() does."""
    result = build(albums, history or [])
    run_sql(db, "\n".join(result.albums_sql))
    run_sql(db, "\n".join(result.ratings_sql))
    return result


def counts(db: sqlite3.Connection) -> dict[str, int]:
    tables = ("albums", "album_lists", "ratings", "rating_imports")
    return {t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables}


def dump(db: sqlite3.Connection) -> dict[str, list[tuple]]:
    tables = ("albums", "album_lists", "ratings", "rating_imports")
    return {t: db.execute(f"SELECT * FROM {t} ORDER BY 1, 2").fetchall() for t in tables}


def row(db: sqlite3.Connection, sql: str, *args: Any) -> tuple | None:
    return db.execute(sql, args).fetchone()


def album_id(db: sqlite3.Connection, sid: str) -> int | None:
    r = row(db, "SELECT id FROM albums WHERE spotify_id = ?", sid)
    return r[0] if r else None


def rating(db: sqlite3.Connection, sid: str) -> int | None:
    r = row(db, "SELECT r.rating FROM ratings r JOIN albums a ON a.id = r.album_id WHERE a.spotify_id = ?", sid)
    return r[0] if r else None


def on_list(db: sqlite3.Connection, sid: str) -> str | None:
    """The album's 1001 id if it's on the 1001 list."""
    r = row(
        db,
        "SELECT al.external_id FROM album_lists al JOIN albums a ON a.id = al.album_id WHERE a.spotify_id = ?",
        sid,
    )
    return r[0] if r else None


def select(literal: str) -> Any:
    """What SQLite makes of an SQL literal."""
    with closing(sqlite3.connect(":memory:")) as conn:
        return conn.execute(f"SELECT {literal}").fetchone()[0]


def rate_on_site(db: sqlite3.Connection, sid: str, stars: int) -> None:
    db.execute(
        "INSERT INTO ratings (album_id, rating, rated_at) VALUES (?, ?, ?) "
        "ON CONFLICT (album_id) DO UPDATE SET rating = excluded.rating, rated_at = excluded.rated_at",
        (album_id(db, sid), stars, "2025-01-01T00:00:00.000Z"),
    )


# --- q() ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    ["Don't", "''", "back\\slash\\", "emoji 🎸 and ünïcödé", "new\nline\ttab", "", "-- not a comment; DROP TABLE x"],
)
def test_q_round_trips_text_through_sqlite(value: str) -> None:
    assert select(q(value)) == value


def test_q_doubles_apostrophes_and_leaves_backslashes() -> None:
    assert q("Don't") == "'Don''t'"
    assert q("a\\'b") == "'a\\''b'"


@pytest.mark.parametrize(
    ("value", "literal"),
    [(None, "NULL"), (True, "1"), (False, "0"), (0, "0"), (-12, "-12"), (2**40, "1099511627776"), (4.45, "4.45")],
)
def test_q_scalars(value: object, literal: str) -> None:
    assert q(value) == literal


def test_q_lists_and_dicts_become_json() -> None:
    assert q(["rock", "pop-rock"]) == """'["rock","pop-rock"]'"""
    assert q([{"url": "https://x/it's", "width": None}]) == """'[{"url":"https://x/it''s","width":null}]'"""
    assert q([]) == "'[]'"
    assert json.loads(select(q(["Björk", "🎹"]))) == ["Björk", "🎹"]


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, [math.nan], {"x": math.inf}])
def test_q_refuses_nan_and_infinity(value: object) -> None:
    with pytest.raises(ValueError):
        q(value)


def test_q_strips_nul_and_control_characters() -> None:
    assert q("a\x00b\x07c\x1bd\x7fe") == "'abcde'"
    assert q("keeps\ttab\nand newline\r") == "'keeps\ttab\nand newline\r'"


# --- validate() and partition() -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": "   "},
        {"name": None},
        {"artist": ""},
        {"artist": "\x00"},
        {"spotifyId": None},
        {"id": ""},
        {"releaseDate": "1899"},
        {"releaseDate": "2101-01-01"},
        {"votes": -1},
        {"votes": 1.5},
        {"votes": True},
        {"averageRating": 5.01},
        {"averageRating": -0.1},
        {"averageRating": math.nan},
        {"averageRating": "4"},
        {"controversialScore": math.inf},
        {"genres": "rock"},
        {"styles": [1]},
        {"images": {"url": "x"}},
        {"globalReviewsUrl": 7},
    ],
)
def test_validate_refuses_what_the_checks_would(overrides: dict[str, Any]) -> None:
    assert sync_sql.validate(album(1, **overrides)) is not None


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"releaseDate": None},
        {"releaseDate": "19xx"},
        {"releaseDate": "1900"},
        {"releaseDate": "2100"},
        {"votes": None, "averageRating": None, "controversialScore": None, "globalReviewsUrl": None},
        {"averageRating": 0},
        {"averageRating": 5},
        {"genres": None, "styles": [], "images": None},
    ],
)
def test_validate_accepts_good_albums(overrides: dict[str, Any]) -> None:
    assert sync_sql.validate(album(1, **overrides)) is None


def test_partition_skips_bad_rows_and_duplicates() -> None:
    albums = [album(1), album(2, name=""), "junk", album(3, id=spotify_id(1)), album(4, spotifyId=spotify_id(1))]
    good, problems = sync_sql.partition(albums)
    assert [a["name"] for a in good] == ["Album 1"]
    assert len(problems) == 4
    assert "1001 id" in problems[2] and "Spotify id" in problems[3]


def test_covers_tolerate_missing_sizes_and_sort_largest_first() -> None:
    a = album(
        1,
        images=[
            {"url": "https://a/small", "width": 64, "height": 64},
            {"url": "https://a/nosize"},
            {"url": "https://a/big", "width": 640, "height": 640},
            {"width": 10},
            "junk",
        ],
    )
    assert sync_sql.covers(a) == [
        {"url": "https://a/big", "width": 640, "height": 640},
        {"url": "https://a/small", "width": 64, "height": 64},
        {"url": "https://a/nosize", "width": None, "height": None},
    ]


# --- Loading albums -----------------------------------------------------------------------------------------


def test_fresh_load(db: sqlite3.Connection) -> None:
    albums = [album(n) for n in range(30)]
    history = [history_entry(albums[0], 4), history_entry(albums[1], 2), history_entry(albums[2], None)]
    result = sync(db, albums, history)
    assert (result.albums, result.ratings, result.skipped) == (30, 2, [])
    assert counts(db) == {"albums": 30, "album_lists": 30, "ratings": 2, "rating_imports": 2}
    stored = row(db, "SELECT title, artist, year, genres, covers FROM albums WHERE spotify_id = ?", spotify_id(0))
    assert stored[:3] == ("Album 0", "Artist 0", 1977)
    assert json.loads(stored[3]) == ["rock"]
    assert [c["width"] for c in json.loads(stored[4])] == [640, 300]
    stats = row(db, "SELECT external_id, url, votes, average_rating, controversial_score FROM album_lists LIMIT 1")
    assert stats == (spotify_id(0), albums[0]["globalReviewsUrl"], 100, 3.5, 0.8)
    assert rating(db, spotify_id(0)) == 4


def test_second_run_changes_nothing(db: sqlite3.Connection) -> None:
    albums = [album(n) for n in range(20)]
    history = [history_entry(albums[0], 5)]
    sync(db, albums, history)
    run_sql(db, "\n".join(links_sql({spotify_id(1): "https://en.wikipedia.org/wiki/Album_1"})))
    run_sql(db, "\n".join(durations_sql({spotify_id(2): 2_400_000})))
    before = dump(db)
    sync(db, albums, history)
    assert dump(db) == before


def test_stats_are_refreshed(db: sqlite3.Connection) -> None:
    sync(db, [album(1)])
    sync(db, [album(1, name="New Title", votes=999, averageRating=4.2)])
    assert row(db, "SELECT title FROM albums")[0] == "New Title"
    assert row(db, "SELECT votes, average_rating FROM album_lists") == (999, 4.2)


def test_album_leaving_the_pool_keeps_album_and_rating(db: sqlite3.Connection) -> None:
    albums = [album(n) for n in range(5)]
    sync(db, albums, [history_entry(albums[4], 3)])
    sync(db, albums[:4], [history_entry(albums[4], 3)])
    assert counts(db) == {"albums": 5, "album_lists": 4, "ratings": 1, "rating_imports": 1}
    assert on_list(db, spotify_id(4)) is None
    assert rating(db, spotify_id(4)) == 3


def test_album_returning_to_the_pool_is_listed_again(db: sqlite3.Connection) -> None:
    albums = [album(n) for n in range(5)]
    sync(db, albums)
    sync(db, albums[:4])
    sync(db, albums)
    assert on_list(db, spotify_id(4)) == spotify_id(4)
    assert counts(db)["albums"] == 5


# --- Spotify id changes -------------------------------------------------------------------------------------


def test_changed_spotify_id_rekeys_the_album_and_keeps_its_rating(db: sqlite3.Connection) -> None:
    old = album(1)
    sync(db, [old, album(2)], [history_entry(old, 4)])
    rate_on_site(db, old["spotifyId"], 5)
    db.execute("UPDATE albums SET wikipedia_url = 'https://en.wikipedia.org/wiki/X', duration_ms = 1000")
    original_id = album_id(db, old["spotifyId"])

    new_sid = spotify_id(1, prefix="n")
    renamed = album(1, spotifyId=new_sid)  # same 1001 id, new Spotify id
    sync(db, [renamed, album(2)], [history_entry(renamed, 4)])

    assert counts(db) == {"albums": 2, "album_lists": 2, "ratings": 1, "rating_imports": 1}
    assert album_id(db, new_sid) == original_id
    assert album_id(db, old["spotifyId"]) is None
    assert rating(db, new_sid) == 5
    assert on_list(db, new_sid) == old["id"]
    assert row(db, "SELECT wikipedia_url, duration_ms FROM albums WHERE id = ?", original_id) == (
        "https://en.wikipedia.org/wiki/X",
        1000,
    )


def test_changed_spotify_id_already_held_by_another_album_fails_nothing(db: sqlite3.Connection) -> None:
    old = album(1)
    sync(db, [old, album(2)], [history_entry(old, 4)])
    taken = spotify_id(9, prefix="n")
    # An album no longer in the pool already holds the new Spotify id.
    db.execute("INSERT INTO albums (spotify_id, title, artist) VALUES (?, 'Other', 'Someone')", (taken,))

    sync(db, [album(1, spotifyId=taken), album(2)])

    assert counts(db) == {"albums": 3, "album_lists": 2, "ratings": 1, "rating_imports": 1}
    assert rating(db, old["spotifyId"]) == 4  # the rated album is kept, off the list
    assert on_list(db, old["spotifyId"]) is None
    assert on_list(db, taken) == old["id"]  # the holder of the new id takes the 1001 entry
    assert row(db, "SELECT title FROM albums WHERE spotify_id = ?", taken)[0] == "Album 1"


def test_swapped_spotify_ids_fail_nothing(db: sqlite3.Connection) -> None:
    a, b = album(1), album(2)
    sync(db, [a, b], [history_entry(a, 2), history_entry(b, 5)])
    sync(db, [album(1, spotifyId=b["spotifyId"]), album(2, spotifyId=a["spotifyId"])])
    assert counts(db) == {"albums": 2, "album_lists": 2, "ratings": 2, "rating_imports": 2}
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_changed_spotify_id_is_followed_even_in_a_week_the_row_is_bad(db: sqlite3.Connection) -> None:
    old = album(1)
    sync(db, [old, album(2)], [history_entry(old, 4)])
    new_sid = spotify_id(1, prefix="n")
    result = sync(db, [album(1, spotifyId=new_sid, name=""), album(2)])
    assert len(result.skipped) == 1
    assert rating(db, new_sid) == 4
    assert on_list(db, new_sid) == old["id"]
    sync(db, [album(1, spotifyId=new_sid), album(2)])
    assert counts(db) == {"albums": 2, "album_lists": 2, "ratings": 1, "rating_imports": 1}


def test_list_entry_never_takes_another_albums_1001_id(db: sqlite3.Connection) -> None:
    sync(db, [album(1), album(2)])
    # An album whose own entry would move to a 1001 id another entry has, and a new album that would reuse one.
    run_sql(db, sync_sql.upsert_list_entry_sql(album(2, id=spotify_id(1))))
    db.execute("INSERT INTO albums (spotify_id, title, artist) VALUES ('fresh', 'T', 'A')")
    run_sql(db, sync_sql.upsert_list_entry_sql(album(3, spotifyId="fresh", id=spotify_id(1))))
    assert db.execute("SELECT external_id FROM album_lists ORDER BY album_id").fetchall() == [
        (spotify_id(1),),
        (spotify_id(2),),
    ]


# --- Bad rows -----------------------------------------------------------------------------------------------


def test_bad_rows_are_skipped_not_fatal(db: sqlite3.Connection) -> None:
    albums = [album(n) for n in range(5)]
    sync(db, albums)
    bad = [
        album(0, name=""),  # was fine last week
        album(1, releaseDate="1066"),
        album(2, averageRating=math.nan),
        album(3, votes=-5),
        album(4),
        album(5, controversialScore=math.inf),  # new and bad
        album(6, images=[{"url": "https://x/no-size"}]),  # new, sizes missing: fine
    ]
    result = sync(db, bad)
    assert result.albums == 2 and len(result.skipped) == 5
    assert counts(db)["albums"] == 6
    for n in range(5):  # still in the pool, so still listed, as last week
        assert on_list(db, spotify_id(n)) == spotify_id(n)
    assert row(db, "SELECT title FROM albums WHERE spotify_id = ?", spotify_id(0))[0] == "Album 0"


def fake_d1(monkeypatch: Any, db: sqlite3.Connection, albums: list[Any], history: list[Any]) -> None:
    """Point main() at canned 1001 downloads and the test database instead of the network and D1."""
    downloads = {sync_sql.STATS_URL: {"albums": albums}, sync_sql.PROJECT_URL: {"history": history}}
    monkeypatch.setattr(sync_sql, "download_json", downloads.__getitem__)
    monkeypatch.setattr(sync_sql, "d1_write", lambda statements: run_sql(db, "\n".join(statements)))
    monkeypatch.setattr(sync_sql, "d1_query", lambda sql: db.execute(sql).fetchall())


def test_too_few_albums_is_refused(monkeypatch: Any, db: sqlite3.Connection) -> None:
    fake_d1(monkeypatch, db, [album(n) for n in range(999)], [])
    with pytest.raises(SystemExit, match="Only 999 albums"):
        sync_sql.main()
    assert counts(db)["albums"] == 0


def test_main_loads_d1(monkeypatch: Any, db: sqlite3.Connection, capsys: Any) -> None:
    albums = [album(n) for n in range(1000)] + [album(1000, name=" ")]
    fake_d1(monkeypatch, db, albums, [history_entry(albums[0], 3)])
    sync_sql.main()
    assert "::warning::Skipped album #1000" in capsys.readouterr().out
    assert counts(db) == {"albums": 1000, "album_lists": 1000, "ratings": 1, "rating_imports": 1}


# --- Ratings ------------------------------------------------------------------------------------------------


def test_site_rating_is_never_overwritten(db: sqlite3.Connection) -> None:
    a = album(1)
    sync(db, [a])
    rate_on_site(db, a["spotifyId"], 5)
    sync(db, [a], [history_entry(a, 1)])
    assert rating(db, a["spotifyId"]) == 5
    assert counts(db)["rating_imports"] == 1  # the 1001 rating now counts as seen


def test_imported_rating_is_not_overwritten_by_a_changed_1001_rating(db: sqlite3.Connection) -> None:
    a = album(1)
    sync(db, [a], [history_entry(a, 2)])
    sync(db, [a], [history_entry(a, 4)])
    assert rating(db, a["spotifyId"]) == 2


def test_cleared_rating_is_not_imported_again(db: sqlite3.Connection) -> None:
    a = album(1)
    sync(db, [a], [history_entry(a, 3)])
    db.execute("DELETE FROM ratings")  # cleared on the site
    sync(db, [a], [history_entry(a, 3)])
    assert rating(db, a["spotifyId"]) is None
    assert counts(db)["rating_imports"] == 1


def test_favourite_without_stars_gets_the_1001_rating_and_stays_a_favourite(db: sqlite3.Connection) -> None:
    a = album(1)
    sync(db, [a])
    db.execute("INSERT INTO ratings (album_id, favourite) VALUES (?, 1)", (album_id(db, a["spotifyId"]),))
    sync(db, [a], [history_entry(a, 4)])
    assert row(db, "SELECT rating, favourite, rated_at FROM ratings") == (4, 1, "2024-03-11T04:15:13.965Z")


def test_favourite_with_a_cleared_rating_is_not_rated_again(db: sqlite3.Connection) -> None:
    a = album(1)
    sync(db, [a], [history_entry(a, 3)])
    db.execute("UPDATE ratings SET favourite = 1, rating = NULL, rated_at = NULL")  # stars cleared on the site
    sync(db, [a], [history_entry(a, 3)])
    assert row(db, "SELECT rating, favourite FROM ratings") == (None, 1)


@pytest.mark.parametrize("value", ["did-not-listen", None, True, 3.0])
def test_non_ratings_are_skipped(db: sqlite3.Connection, value: Any) -> None:
    a = album(1)
    result = sync(db, [a], [history_entry(a, value)])
    assert result.ratings == 0 and result.skipped_ratings == []
    assert counts(db)["ratings"] == counts(db)["rating_imports"] == 0


@pytest.mark.parametrize(
    "entry",
    [
        history_entry(album(1), 6),
        history_entry(album(1), 0),
        history_entry(album(1), 4, generated_at="12/01/2024"),
        {"album": {}, "rating": 3, "generatedAt": "2024-01-01T00:00:00Z"},
    ],
)
def test_bad_ratings_are_skipped_not_fatal(db: sqlite3.Connection, entry: dict[str, Any]) -> None:
    result = sync(db, [album(1)], [entry, history_entry(album(2), 4)])
    assert len(result.skipped_ratings) == 1
    assert counts(db)["ratings"] == 0  # album 2 isn't in the pool, so it has no row to rate


def test_rating_for_an_album_not_in_the_database_is_ignored(db: sqlite3.Connection) -> None:
    sync(db, [album(1)], [history_entry(album(7), 4)])
    assert counts(db) == {"albums": 1, "album_lists": 1, "ratings": 0, "rating_imports": 0}


# --- Links and durations ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "junk",
    [
        "https://en.wikipedia.org/wiki/Rumours\n",
        "http://en.wikipedia.org/wiki/Rumours",
        "https://en.wikipedia.org.evil.com/wiki/Rumours",
        "https://en.wikipedia.org/w/index.php?title=Rumours",
        "https://en.wikipedia.org/wiki/",
        "https://en.wikipedia.org/wiki/Two words",
        "javascript:alert(1)",
        "",
    ],
)
def test_links_refuse_junk(junk: str) -> None:
    assert links_sql({spotify_id(1): junk}) == []


def test_links_never_replace_a_stored_link(db: sqlite3.Connection) -> None:
    sid, good = spotify_id(1), "https://en.wikipedia.org/wiki/Rumours_(album)"
    sync(db, [album(1)])
    run_sql(db, "\n".join(links_sql({sid: good})))
    run_sql(db, "\n".join(links_sql({sid: "https://en.wikipedia.org/wiki/Other"})))
    assert row(db, "SELECT wikipedia_url FROM albums")[0] == good


def test_link_with_an_apostrophe_is_stored(db: sqlite3.Connection) -> None:
    url = "https://en.wikipedia.org/wiki/Sgt._Pepper's_Lonely_Hearts_Club_Band"
    sync(db, [album(1)])
    run_sql(db, "\n".join(links_sql({spotify_id(1): url})))
    assert row(db, "SELECT wikipedia_url FROM albums")[0] == url


def test_durations_skip_junk(db: sqlite3.Connection) -> None:
    sync(db, [album(1), album(2), album(3)])
    run_sql(db, "\n".join(durations_sql({spotify_id(1): 2_000_000, spotify_id(2): 0, spotify_id(3): True})))
    assert db.execute("SELECT duration_ms FROM albums ORDER BY id").fetchall() == [(2_000_000,), (None,), (None,)]


# --- The migration it relies on ------------------------------------------------------------------------------


def test_migration_0004_backfills_imports_and_protects_rated_albums(bare_db: sqlite3.Connection) -> None:
    conn = bare_db
    for path in MIGRATIONS[:4]:
        apply_migration(conn, path)
    conn.execute(
        "INSERT INTO albums (spotify_id, title, artist, apple_music_url) VALUES "
        "('a', 'T', 'A', 'https://music.apple.com/album/1'), ('b', 'T', 'A', NULL)"
    )
    conn.execute("INSERT INTO ratings (album_id, rating, rated_at) VALUES (1, 4, '2025-01-01T00:00:00.000Z')")
    apply_migration(conn, MIGRATIONS[4])
    assert conn.execute("SELECT album_id FROM rating_imports").fetchall() == [(1,)]
    assert conn.execute("SELECT count(apple_music_url) FROM albums").fetchone()[0] == 0
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM albums WHERE id = 1")


def test_migration_0005_keeps_ratings_and_allows_a_favourite_without_stars(bare_db: sqlite3.Connection) -> None:
    conn = bare_db
    for path in MIGRATIONS[:5]:
        apply_migration(conn, path)
    conn.execute(
        "INSERT INTO albums (spotify_id, title, artist) VALUES ('a', 'T', 'A'), ('b', 'T', 'A'), ('c', 'T', 'A')"
    )
    conn.execute("INSERT INTO ratings (album_id, rating, favourite, rated_at) VALUES (1, 4, 1, '2025-01-01T00:00:00Z')")
    apply_migration(conn, MIGRATIONS[5])
    assert conn.execute("SELECT * FROM ratings").fetchall() == [(1, 4, 1, "2025-01-01T00:00:00Z")]
    conn.execute("INSERT INTO ratings (album_id, favourite) VALUES (2, 1)")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO ratings (album_id, favourite) VALUES (3, 0)")  # neither stars nor a favourite
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO ratings (album_id, rating) VALUES (3, 2)")  # stars with no date
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM albums WHERE id = 2")
