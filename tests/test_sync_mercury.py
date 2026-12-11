"""sync_mercury.py: reading the shortlists off Wikipedia, matching them to albums, and the SQL it writes."""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest

import sync_mercury
from conftest import run_sql
from fetch_durations import Stop
from sync_mercury import Entry, plan, search, shortlists

# The article's table, in the shapes Wikipedia uses: a list of nominees, <br>-separated ones, semicolons,
# footnote markers, a red link, and a row that isn't a year.
ARTICLE = """
<table class="wikitable">
<tr><th>Year</th><th>Winner</th><th>Shortlisted nominees</th><th>Image</th><th>Ref(s)</th></tr>
<tr><td>1992 (1st)</td>
  <td>Primal Scream - <i><a href="/wiki/Screamadelica" title="Screamadelica">Screamadelica</a></i><sup>[a]</sup></td>
  <td><ul><li>Barry Adamson - <i><a href="/wiki/Soul_Murder">Soul Murder</a></i></li>
      <li>Jah Wobble's Invaders of the Heart - <i>Rising Above Bedlam</i></li></ul></td>
  <td></td><td><sup>[1]</sup></td></tr>
<tr><th>1993 (2nd)</th>
  <td>Suede - <i><a href="/wiki/Suede_(album)">Suede</a></i></td>
  <td>Apache Indian - <i>No Reservations</i>;<br>
    The Auteurs - <i><a href="/w/index.php?title=New_Wave&amp;redlink=1">New Wave</a></i>;
    Stan Tracey - <i>Portraits Plus</i></td>
  <td></td><td></td></tr>
<tr><td>Notes</td><td colspan="4">Not a year</td></tr>
</table>
""".replace(" - ", " \u2013 ")


def test_reads_winners_and_shortlists() -> None:
    got = shortlists(ARTICLE)
    assert [(e.year, e.artist, e.title, e.winner) for e in got] == [
        (1992, "Primal Scream", "Screamadelica", True),
        (1992, "Barry Adamson", "Soul Murder", False),
        (1992, "Jah Wobble's Invaders of the Heart", "Rising Above Bedlam", False),
        (1993, "Suede", "Suede", True),
        (1993, "Apache Indian", "No Reservations", False),
        (1993, "The Auteurs", "New Wave", False),
        (1993, "Stan Tracey", "Portraits Plus", False),
    ]


def test_keeps_article_links_but_not_red_links() -> None:
    got = {e.title: e.wikipedia_url for e in shortlists(ARTICLE)}
    assert got["Screamadelica"] == "https://en.wikipedia.org/wiki/Screamadelica"
    assert got["Suede"] == "https://en.wikipedia.org/wiki/Suede_(album)"
    assert got["New Wave"] is None
    assert got["Rising Above Bedlam"] is None


def test_key_is_a_slug() -> None:
    assert Entry(2024, "Barry Can't Swim", "When Will We Land?", False).key == "2024-barry-can-t-swim-when-will-we-land"
    long = Entry(2001, "PJ Harvey", "Stories from the City, Stories from the Sea", True)
    assert long.key == "2001-pj-harvey-stories-from-the-city-stories-from-the-sea"


def test_same_ignores_editions_case_and_the() -> None:
    assert sync_mercury.same("Different Class (Deluxe Edition)", "Different Class")
    assert sync_mercury.same("OK Computer - 2017 Remaster", "OK Computer")
    assert sync_mercury.same("The Auteurs", "Auteurs", artist=True)
    assert sync_mercury.same("Florence + the Machine", "Florence and the Machine", artist=True)
    assert sync_mercury.same("Beyoncé", "Beyonce", artist=True)


def test_same_artist_is_lenient() -> None:
    assert sync_mercury.same_artist(["Roni Size", "Reprazent"], "Roni Size & Reprazent")
    assert sync_mercury.same_artist(["The London Suede"], "Suede")
    assert sync_mercury.same_artist(["King Creosote", "Jon Hopkins"], "King Creosote & Jon Hopkins")
    assert not sync_mercury.same_artist(["Blur"], "Suede")


def test_symbol_titles_and_parts_match() -> None:
    assert sync_mercury.same("÷", "÷ (Deluxe)")
    assert not sync_mercury.same("÷", "x")
    assert sync_mercury.same(
        "Everything Not Saved Will Be Lost Pt. 1", "Everything Not Saved Will Be Lost \u2013 Part 1"
    )


def test_drops_a_withdrawn_note() -> None:
    e = sync_mercury.entry(
        ("Gorillaz \u2013 Gorillaz (nomination withdrawn at the request of the band)", None), 2001, False
    )
    assert e is not None and e.title == "Gorillaz"


def spotify_album(sid: str, name: str, artist: str, year: str = "2024") -> dict[str, Any]:
    return {
        "id": sid,
        "name": name,
        "artists": [{"name": artist}],
        "release_date": f"{year}-05-01",
        "images": [{"url": f"https://i.scdn.co/image/{sid}", "width": 640, "height": 640}],
    }


def test_search_picks_the_matching_album_and_falls_back_to_a_plain_query() -> None:
    e = Entry(2024, "English Teacher", "This Could Be Texas", True)
    asked: list[str] = []

    def get(url: str) -> dict[str, Any]:
        asked.append(url)
        if len(asked) == 1:
            return {"albums": {"items": [spotify_album("x", "Something Else", "English Teacher")]}}
        return {"albums": {"items": [spotify_album("y", "This Could Be Texas", "English Teacher")]}}

    assert search(get, e)["id"] == "y"
    assert len(asked) == 2


def test_search_stops_when_spotify_fails() -> None:
    with pytest.raises(Stop):
        search(lambda url: None, Entry(2024, "A", "B", False))


def albums_in(db: sqlite3.Connection) -> list[tuple]:
    return db.execute(
        "SELECT a.title, a.spotify_id, a.year, al.year, al.winner, al.external_id, a.wikipedia_url FROM albums a"
        " JOIN album_lists al ON al.album_id = a.id JOIN lists l ON l.id = al.list_id"
        " WHERE l.slug = 'mercury' ORDER BY al.year, a.title"
    ).fetchall()


def run_plan(db: sqlite3.Connection, entries: list[Entry], find) -> Any:
    rows = db.execute("SELECT id, spotify_id, title, artist FROM albums")
    albums = [dict(zip(("id", "spotifyId", "title", "artist"), r, strict=True)) for r in rows]
    mercury = "(SELECT id FROM lists WHERE slug = 'mercury')"
    on_list = dict(db.execute(f"SELECT external_id, album_id FROM album_lists WHERE list_id = {mercury}"))
    return plan(entries, albums, on_list, find, lambda sql: run_sql(db, "\n".join(sql)))


def test_plan_reuses_albums_adds_new_ones_and_is_rerunnable(db: sqlite3.Connection) -> None:
    run_sql(
        db,
        "INSERT INTO albums (id, spotify_id, title, artist) VALUES"
        " (7, 'scream1001', 'Screamadelica', 'Primal Scream'), (8, 'texas', 'Texas (2024 Remaster)', 'Someone');",
    )
    entries = [
        Entry(1992, "Primal Scream", "Screamadelica", True, "https://en.wikipedia.org/wiki/Screamadelica"),
        Entry(1992, "Barry Adamson", "Soul Murder", False),
        Entry(1993, "Stan Tracey", "Portraits Plus", False),
        Entry(2024, "English Teacher", "This Could Be Texas", True),
    ]
    found = {
        "Soul Murder": spotify_album("soul", "Soul Murder (Remastered)", "Barry Adamson", "1992"),
        "This Could Be Texas": {"id": "texas"},  # an album already in D1 under this Spotify id
    }
    asked: list[str] = []

    def find(e: Entry):
        asked.append(e.title)
        return found.get(e.title)

    run_plan(db, entries, find)
    assert asked == ["Soul Murder", "Portraits Plus", "This Could Be Texas"]  # Screamadelica matched by name
    assert albums_in(db) == [
        (
            "Screamadelica",
            "scream1001",
            None,
            1992,
            1,
            "1992-primal-scream-screamadelica",
            "https://en.wikipedia.org/wiki/Screamadelica",
        ),
        ("Soul Murder", "soul", 1992, 1992, 0, "1992-barry-adamson-soul-murder", None),
        ("Portraits Plus", None, None, 1993, 0, "1993-stan-tracey-portraits-plus", None),
        ("Texas (2024 Remaster)", "texas", None, 2024, 1, "2024-english-teacher-this-could-be-texas", None),
    ]
    assert db.execute("SELECT covers FROM albums WHERE spotify_id = 'soul'").fetchone()[0].startswith('[{"url"')

    # A second run finds nothing new to do.
    asked.clear()
    run_plan(db, entries, find)
    assert asked == []
    assert len(albums_in(db)) == 4


def test_plan_never_puts_one_album_on_the_list_twice(db: sqlite3.Connection) -> None:
    entries = [Entry(2001, "A", "One", False), Entry(2002, "A", "Two", False)]
    run_plan(db, entries, lambda e: spotify_album("same", e.title, "A"))
    assert [r[0] for r in albums_in(db)] == ["One"]


def test_plan_saves_what_it_has_when_spotify_stops(db: sqlite3.Connection) -> None:
    def find(e: Entry):
        if e.title == "Two":
            raise Stop("429")
        return spotify_album(e.title.lower(), e.title, "A")

    run_plan(db, [Entry(2001, "A", "One", False), Entry(2002, "A", "Two", False)], find)
    assert [r[0] for r in albums_in(db)] == ["One"]


def test_search_logs_what_spotify_offered_when_nothing_matches() -> None:
    e = Entry(2015, "Slaves", "Are You Satisfied?", False)
    asked: list[str] = []
    logged: list[str] = []

    def get(url: str) -> dict[str, Any]:
        asked.append(url)
        if len(asked) == 2:
            raise sync_mercury.NotFound(url)
        return {"albums": {"items": [spotify_album("x", "Are You Satisfied?", "Soft Play", "2015")]}}

    assert search(get, e, logged.append) is None
    assert len(asked) == 3  # artist and title, plain words, then the title alone
    assert logged == [
        "  no Spotify match for 2015 Slaves - Are You Satisfied?. Spotify offered:\n"
        '    album:"Are You Satisfied?" artist:"Slaves": "Are You Satisfied?" by Soft Play (2015)\n'
        "    Slaves Are You Satisfied?: not found\n"
        '    album:"Are You Satisfied?": "Are You Satisfied?" by Soft Play (2015)'
    ]


def test_plan_reuses_an_album_whose_artist_is_written_differently(db: sqlite3.Connection) -> None:
    run_sql(db, "INSERT INTO albums (id, spotify_id, title, artist) VALUES (5, 'forms1001', 'New Forms', 'Roni Size');")
    asked: list[str] = []
    run_plan(db, [Entry(1997, "Roni Size & Reprazent", "New Forms", True)], lambda e: asked.append(e.title))
    assert asked == []  # matched in D1, without a search
    assert [(r[0], r[1]) for r in albums_in(db)] == [("New Forms", "forms1001")]


def test_plan_does_not_reuse_an_album_by_another_artist(db: sqlite3.Connection) -> None:
    run_sql(db, "INSERT INTO albums (id, spotify_id, title, artist) VALUES (5, 'moby', 'Play', 'Moby');")
    run_plan(db, [Entry(1995, "Joanna MacGregor", "Play", False)], lambda e: None)
    assert [(r[0], r[1]) for r in albums_in(db)] == [("Play", None)]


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
    assert albums_in(db) == []
    assert [r[0] for r in db.execute("SELECT id FROM albums ORDER BY id")] == [1, 3, 4]
    assert db.execute("SELECT count(*) FROM album_lists").fetchone()[0] == 1  # Dummy, on 1001
