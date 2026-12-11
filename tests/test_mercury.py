"""mercury.py: reading the shortlists off Wikipedia, matching names, searching Spotify, and the list's file."""

from __future__ import annotations

import json
import pathlib
from typing import Any

import pytest

import mercury
from fetch_durations import Stop
from mercury import Entry, search, shortlists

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
    assert mercury.same("Different Class (Deluxe Edition)", "Different Class")
    assert mercury.same("OK Computer - 2017 Remaster", "OK Computer")
    assert mercury.same("The Auteurs", "Auteurs", artist=True)
    assert mercury.same("Florence + the Machine", "Florence and the Machine", artist=True)
    assert mercury.same("Beyoncé", "Beyonce", artist=True)


def test_same_artist_is_lenient() -> None:
    assert mercury.same_artist(["Roni Size", "Reprazent"], "Roni Size & Reprazent")
    assert mercury.same_artist(["The London Suede"], "Suede")
    assert mercury.same_artist(["King Creosote", "Jon Hopkins"], "King Creosote & Jon Hopkins")
    assert not mercury.same_artist(["Blur"], "Suede")


def test_symbol_titles_and_parts_match() -> None:
    assert mercury.same("÷", "÷ (Deluxe)")
    assert not mercury.same("÷", "x")
    assert mercury.same("Everything Not Saved Will Be Lost Pt. 1", "Everything Not Saved Will Be Lost \u2013 Part 1")


def test_drops_a_withdrawn_note() -> None:
    e = mercury.entry(("Gorillaz \u2013 Gorillaz (nomination withdrawn at the request of the band)", None), 2001, False)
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


def by_url(answers: dict[str, Any]):
    """A fake Spotify: the first answer whose key is in the URL, else no albums."""

    def get(url: str) -> Any:
        for part, answer in answers.items():
            if part in url:
                if isinstance(answer, Exception):
                    raise answer
                return answer
        return {"albums": {"items": []}, "artists": {"items": []}, "items": []}

    return get


def test_search_logs_what_spotify_offered_when_nothing_matches() -> None:
    e = Entry(2015, "Slaves", "Are You Satisfied?", False)
    logged: list[str] = []
    offered = {"albums": {"items": [spotify_album("x", "Are You Satisfied?", "Soft Play", "2015")]}}
    get = by_url(
        {
            "type=artist": {"artists": {"items": [{"id": "slaves", "name": "SLAVES"}]}},
            "/artists/slaves/albums": {"items": [spotify_album("b", "Beautiful Death", "SLAVES", "2018")]},
            "Slaves+Are": mercury.NotFound(404),
            "type=album": offered,
        }
    )
    assert search(get, e, logged.append) is None
    assert logged == [
        "  no Spotify match for 2015 Slaves - Are You Satisfied?. Spotify offered:\n"
        '    album:"Are You Satisfied?" artist:"Slaves": "Are You Satisfied?" by Soft Play (2015)\n'
        "    Slaves Are You Satisfied?: not found\n"
        '    album:"Are You Satisfied?": "Are You Satisfied?" by Soft Play (2015)\n'
        '    SLAVES\'s albums: "Beautiful Death" by SLAVES (2018)'
    ]


def test_search_falls_back_to_the_artists_own_albums() -> None:
    e = Entry(2010, "Paul Weller", "Wake Up the Nation", False)
    weller = {"id": "weller", "name": "Paul Weller"}
    get = by_url(
        {
            "type=artist": {"artists": {"items": [{"id": "other", "name": "Paul Wellerman"}, weller]}},
            "/artists/weller/albums": {
                "items": [
                    spotify_album("w1", "Wild Wood", "Paul Weller"),
                    spotify_album("w2", "Wake Up The Nation (Deluxe)", "Paul Weller"),
                ]
            },
        }
    )
    assert search(get, e, lambda m: None)["id"] == "w2"


def test_a_composer_before_a_classical_title_is_set_aside() -> None:
    pick = mercury.pick
    bryars = Entry(1993, "Gavin Bryars", "Jesus' Blood Never Failed Me Yet", False)
    assert pick([spotify_album("b", "Bryars: Jesus' Blood Never Failed Me Yet", "Gavin Bryars")], bryars)
    veil = Entry(1992, "John Tavener and Steven Isserlis", "The Protecting Veil", False)
    assert pick([spotify_album("v", "John Tavener: The Protecting Veil", "Steven Isserlis")], veil)
    assert pick([spotify_album("s", "Tavener - Svyati", "John Tavener")], Entry(1997, "John Tavener", "Svyati", False))
    assert pick([spotify_album("a", "Adès: Asyla", "Thomas Adès")], Entry(1999, "Thomas Adès", "Asyla", False))
    # Only a name of the album's own: another title with a colon in it isn't cut short.
    assert not pick([spotify_album("x", "Live: Asyla", "Thomas Adès")], Entry(1999, "Thomas Adès", "Asyla", False))


def test_roman_parts_and_bare_anniversary_notes_match() -> None:
    assert mercury.same("Everything Not Saved Will Be Lost Part I", "Everything Not Saved Will Be Lost \u2013 Part 1")
    assert not mercury.same("Everything Not Saved Will Be Lost Part II", "Everything Not Saved Will Be Lost Part 1")
    assert mercury.same("Decksandrumsandrockandroll 20th anniversary", "Decksandrumsandrockandroll")


def test_the_file_round_trips_one_album_a_line(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "mercury.json"
    entries = [
        Entry(
            1992,
            "Primal Scream",
            "Screamadelica",
            True,
            "https://en.wikipedia.org/wiki/Screamadelica",
            "3Kkocxhs4Ek537j67DFNd7",
        ),
        Entry(1993, "Stan Tracey", "Portraits Plus", False),
    ]
    mercury.dump(entries, path)
    lines = path.read_text().splitlines()
    assert lines[0] == "[" and lines[-1] == "]" and len(lines) == 4
    assert json.loads(lines[2]) == {
        "year": 1993,
        "winner": False,
        "artist": "Stan Tracey",
        "title": "Portraits Plus",
        "spotify": None,
        "wikipedia": None,
    }
    assert mercury.load(path) == entries


@pytest.mark.parametrize(
    "row",
    [
        {"year": 1991, "winner": False, "artist": "A", "title": "B"},
        {"year": 1992, "winner": "no", "artist": "A", "title": "B"},
        {"year": 1992, "winner": False, "artist": " ", "title": "B"},
        {"year": 1992, "winner": False, "artist": "A", "title": "B", "spotify": "short"},
        {"year": 1992, "winner": False, "artist": "A", "title": "B", "wikipedia": "https://example.com/x"},
        {"year": 1992, "winner": False, "artist": "A", "title": "B", "cover": "x"},
    ],
)
def test_the_file_refuses_malformed_entries(tmp_path: pathlib.Path, row: dict[str, Any]) -> None:
    path = tmp_path / "mercury.json"
    path.write_text(json.dumps([row]))
    with pytest.raises(ValueError):
        mercury.load(path)


def test_the_file_refuses_an_album_listed_twice(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "mercury.json"
    path.write_text(json.dumps([{"year": 1992, "winner": False, "artist": "A", "title": "B"}] * 2))
    with pytest.raises(ValueError, match="twice"):
        mercury.load(path)


def test_the_repos_file_loads() -> None:
    entries = mercury.load()
    assert len(entries) >= mercury.MIN_ENTRIES
    assert all(sum(e.winner for e in entries if e.year == y) <= 1 for y in {e.year for e in entries})
