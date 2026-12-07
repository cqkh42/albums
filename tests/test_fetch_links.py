"""fetch_links.py: reading links off pages, remembering misses, and reading 1001 pages politely."""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

import pytest

import fetch_links
from _common import NotFound, OutOfTime, Stats
from conftest import ROOT, album, spotify_id
from fakes import Clock, Opener, http_error, ok
from fetch_links import Blocked, Pacer, fetch_page, find, from_pages, wiki_link

TODAY = dt.date(2026, 12, 7)

PAGE_HTML = """<!DOCTYPE html><html><body>
<a href="https://open.spotify.com/album/xyz">Spotify</a>
<a class="btn" href='https://en.wikipedia.org/wiki/Sgt._Pepper&#39;s_Lonely_Hearts_Club_Band'>Wikipedia</a>
<a href="https://de.wikipedia.org/wiki/Anderes">Wikipedia (de)</a>
</body></html>"""


# --- Reading pages ---------------------------------------------------------------------------------------------


def test_find_reads_the_first_link_and_unescapes_it() -> None:
    assert (
        find(fetch_links.WIKI_LINK, PAGE_HTML) == "https://en.wikipedia.org/wiki/Sgt._Pepper's_Lonely_Hearts_Club_Band"
    )
    assert find(fetch_links.WIKI_LINK, "<p>no links here</p>") is None


@pytest.mark.parametrize(
    "page",
    [
        '<a href="https://en.wikipedia.org/wiki/">empty</a>',
        '<a href="http://en.wikipedia.org/wiki/Rumours">http</a>',
        '<a href="https://en.wikipedia.org.evil.test/wiki/Rumours">look-alike</a>',
        '<a href="https://en.wikipedia.org/wiki/A&#10;B">escaped newline</a>',
        "https://en.wikipedia.org/wiki/Rumours (not a link)",
    ],
)
def test_wiki_link_refuses_junk(page: str) -> None:
    assert wiki_link(page) is None


def test_wiki_link_on_a_real_shaped_page() -> None:
    assert wiki_link(PAGE_HTML) == "https://en.wikipedia.org/wiki/Sgt._Pepper's_Lonely_Hearts_Club_Band"


# --- The links file --------------------------------------------------------------------------------------------


def test_normalize_drops_apple_music_and_junk() -> None:
    raw = {
        "a": {"appleMusic": "https://music.apple.com/album/1", "wikipedia": "https://en.wikipedia.org/wiki/A"},
        "b": {"appleMusic": "https://music.apple.com/album/2"},
        "c": {"checked": "2026-11-30"},
        "d": {"checked": "yesterday"},
        "e": {"wikipedia": "https://en.wikipedia.org/wiki/E\n", "checked": "2026-11-30"},
        "f": "junk",
    }
    assert fetch_links.normalize(raw) == {
        "a": {"wikipedia": "https://en.wikipedia.org/wiki/A"},
        "c": {"checked": "2026-11-30"},
        "e": {"checked": "2026-11-30"},
    }


def test_committed_links_file_is_already_normal() -> None:
    links = json.loads((ROOT / "data" / "album-links.json").read_text())
    assert fetch_links.normalize(links) == links


def test_found_link_replaces_a_checked_marker_but_never_a_link() -> None:
    links: fetch_links.Links = {"a": {"checked": "2026-01-01"}, "b": {"wikipedia": "https://en.wikipedia.org/wiki/B"}}
    assert fetch_links.set_wikipedia(links, "a", "https://en.wikipedia.org/wiki/A")
    assert not fetch_links.set_wikipedia(links, "b", "https://en.wikipedia.org/wiki/Other")
    fetch_links.mark_checked(links, "b", TODAY)
    assert links == {
        "a": {"wikipedia": "https://en.wikipedia.org/wiki/A"},
        "b": {"wikipedia": "https://en.wikipedia.org/wiki/B"},
    }


def test_from_history_takes_valid_links_only() -> None:
    history = [
        {"album": {"spotifyId": "a", "wikipediaUrl": "https://en.wikipedia.org/wiki/A"}},
        {"album": {"spotifyId": "b", "wikipediaUrl": "not a url"}},
        {"album": {"spotifyId": "c"}},
        {"album": None},
        "junk",
    ]
    links: fetch_links.Links = {}
    assert fetch_links.from_history(history, links) == 1
    assert links == {"a": {"wikipedia": "https://en.wikipedia.org/wiki/A"}}


def test_pages_checked_lately_wait_eight_weeks() -> None:
    albums = [album(n) for n in range(4)]
    links: fetch_links.Links = {
        spotify_id(0): {"wikipedia": "https://en.wikipedia.org/wiki/Zero"},
        spotify_id(1): {"checked": (TODAY - dt.timedelta(weeks=3)).isoformat()},
        spotify_id(2): {"checked": (TODAY - dt.timedelta(weeks=8)).isoformat()},
    }
    assert [a["spotifyId"] for a in fetch_links.missing(albums, links)] == [spotify_id(n) for n in (1, 2, 3)]
    assert [a["spotifyId"] for a in fetch_links.page_todo(albums, links, TODAY)] == [spotify_id(2), spotify_id(3)]


# --- Wikidata --------------------------------------------------------------------------------------------------


def wikidata_answer(*pairs: tuple[str, str]) -> dict[str, Any]:
    """A SPARQL JSON result with one row per (Spotify id, article URL)."""
    return {"results": {"bindings": [{"sp": {"value": sid}, "article": {"value": url}} for sid, url in pairs]}}


def test_from_wikidata_stores_found_articles() -> None:
    albums = [album(n) for n in range(3)]
    body = wikidata_answer(
        (spotify_id(0), "https://en.wikipedia.org/wiki/Zero"), (spotify_id(1), "https://en.wikipedia.org/wiki/One\n")
    )
    opener, stats, links = Opener([ok(body)]), Stats(), {}
    assert fetch_links.from_wikidata(albums, links, stats, opener=opener, sleep=Clock().sleep) == 1
    assert links == {spotify_id(0): {"wikipedia": "https://en.wikipedia.org/wiki/Zero"}}
    assert spotify_id(2) in opener.requests[0].data.decode()
    assert stats == {"wikidata 200": 1}


def test_from_wikidata_carries_on_after_a_failed_batch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch_links, "WIKIDATA_BATCH", 1)
    clock = Clock()
    opener = Opener([http_error(404), ok(wikidata_answer((spotify_id(1), "https://en.wikipedia.org/wiki/One")))])
    links: fetch_links.Links = {}
    assert fetch_links.from_wikidata([album(0), album(1)], links, Stats(), opener=opener, sleep=clock.sleep) == 1
    assert list(links) == [spotify_id(1)]


# --- fetch_page --------------------------------------------------------------------------------------------------


def read(script: list[Any], clock: Clock, pacer: Pacer | None = None, deadline: float | None = None) -> str | None:
    return fetch_page(
        "https://1001albumsgenerator.com/albums/x/y",
        pacer or Pacer(),
        Stats(),
        deadline,
        opener=Opener(script),
        **clock.options(),
    )


def test_fetch_page_reads_a_page() -> None:
    assert read([ok(PAGE_HTML)], Clock()) == PAGE_HTML


def test_fetch_page_waits_out_a_429_and_slows_down() -> None:
    clock, pacer = Clock(), Pacer()
    assert read([http_error(429, "30"), ok("page")], clock, pacer) == "page"
    assert clock.sleeps == [30.0]
    assert pacer.delay == fetch_links.PAGE_DELAY * 2


def test_fetch_page_429_without_retry_after_backs_off_by_the_pacer() -> None:
    clock, pacer = Clock(), Pacer()
    assert read([http_error(429), http_error(429), ok("page")], clock, pacer) == "page"
    assert clock.sleeps == [16.0, 32.0]  # twice the doubled delay, each time


def test_fetch_page_403_means_blocked() -> None:
    clock = Clock()
    with pytest.raises(Blocked):
        read([http_error(403)], clock)
    assert clock.sleeps == []


def test_fetch_page_a_very_long_retry_after_means_blocked() -> None:
    with pytest.raises(Blocked):
        read([http_error(429, "3600")], Clock())


def test_fetch_page_404_means_not_found() -> None:
    with pytest.raises(NotFound):
        read([http_error(404)], Clock())


def test_fetch_page_stops_at_the_deadline() -> None:
    clock = Clock()
    with pytest.raises(OutOfTime):
        read([http_error(503, "120")], clock, deadline=clock.now + 60)
    assert clock.sleeps == []


def test_fetch_page_gives_up_on_a_page_after_three_tries() -> None:
    clock = Clock()
    assert read([TimeoutError(), http_error(502), http_error(500)], clock) is None
    assert len(clock.sleeps) == 2


# --- from_pages -------------------------------------------------------------------------------------------------


def test_from_pages_reads_marks_and_stops_when_blocked() -> None:
    albums = [album(n) for n in range(5)]
    opener = Opener([ok(PAGE_HTML), ok("<p>no link</p>"), http_error(404), http_error(403)])
    links: fetch_links.Links = {}
    saves: list[dict] = []
    clock = Clock()
    read_, found = from_pages(
        albums, links, Stats(), TODAY, lambda x: saves.append(dict(x)), opener=opener, **clock.options()
    )
    assert (read_, found) == (2, 1)
    assert links == {
        spotify_id(0): {"wikipedia": "https://en.wikipedia.org/wiki/Sgt._Pepper's_Lonely_Hearts_Club_Band"},
        spotify_id(1): {"checked": "2026-12-07"},
        spotify_id(2): {"checked": "2026-12-07"},
    }
    assert len(opener.requests) == 4  # album 4 is never asked for
    assert clock.sleeps == [fetch_links.PAGE_DELAY] * 3


def test_from_pages_leaves_unreadable_pages_unmarked() -> None:
    links: fetch_links.Links = {}
    clock = Clock()
    opener = Opener([ConnectionResetError()] * 3)
    assert from_pages([album(0)], links, Stats(), TODAY, lambda _: None, opener=opener, **clock.options()) == (0, 0)
    assert links == {}


def test_from_pages_stops_when_the_budget_is_spent() -> None:
    clock = Clock()
    opener = Opener([ok("<p></p>")] * 10)
    read_, _ = from_pages(
        [album(n) for n in range(10)],
        {},
        Stats(),
        TODAY,
        lambda _: None,
        budget=fetch_links.PAGE_DELAY * 2.5,
        opener=opener,
        **clock.options(),
    )
    assert read_ == 3
    assert len(opener.requests) == 3
