"""Fill in Wikipedia links for albums in D1 that don't have one yet.

    python3 scripts/fetch_links.py

The 1001 stats pool has no Wikipedia link, and the project history only has one for albums already
generated. Every run, for every album on a list whose albums.wikipedia_url is still empty, this looks
in three places, cheapest first:

1. the project history (fetched from the 1001 API);
2. Wikidata, in bulk: albums whose Wikidata item carries their Spotify album ID (P2205) and has an English
   Wikipedia article, a few hundred albums per query;
3. the album's public page on 1001albumsgenerator.com, which links to Wikipedia. The site rate-limits hard
   (it answered 429 then 403 to 4 parallel requests), so pages are read one at a time, in a random order,
   slowing down on 429, stopping for the run on 403 (blocked) or a very long Retry-After, and stopping after
   PAGE_BUDGET. Whatever isn't reached is tried again next run.

Found links are written straight to D1 (live and preview) as it goes, never replacing a stored link. The
script never fails the sync.
"""

from __future__ import annotations

import html
import json
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from _common import (
    LIST,
    PROJECT_URL,
    USER_AGENT,
    WIKI_URL,
    NotFound,
    OutOfTime,
    Stats,
    WaitTooLong,
    d1_query,
    d1_write,
    download_json,
    fetch,
    q,
)

WIKIDATA = "https://query.wikidata.org/sparql"
WIKIDATA_BATCH = 300  # Spotify ids per Wikidata query
WIKIDATA_PAUSE = 1.0  # seconds between Wikidata queries
WIKIDATA_TIMEOUT = 60
PAGE_DELAY = 4.0  # seconds between 1001 pages, doubled after each 429 (up to MAX_DELAY)
MAX_DELAY = 60.0
MAX_WAIT = 300.0  # a longer Retry-After stops the page reading for this run
PAGE_ATTEMPTS = 3
PAGE_TIMEOUT = 30
PAGE_BUDGET = 20 * 60  # seconds of page reading per run
SAVE_EVERY = 25  # pages
# Albums on any list without a Wikipedia link, shaped like the 1001 API's albums (globalReviewsUrl is the
# album's 1001 page, NULL for an album only on another list).
TODO_SQL = (
    "SELECT a.spotify_id AS spotifyId, al.url AS globalReviewsUrl FROM albums a"
    f" LEFT JOIN album_lists al ON al.album_id = a.id AND al.list_id = (SELECT id FROM lists WHERE slug = {q(LIST)})"
    " WHERE a.spotify_id IS NOT NULL AND a.wikipedia_url IS NULL"
    " AND EXISTS (SELECT 1 FROM album_lists x WHERE x.album_id = a.id)"
)
SPOTIFY_ID = re.compile(r"[0-9A-Za-z]{22}")
PAGE = re.compile(r"https://1001albumsgenerator\.com/albums/[^/?#]+/[^/?#]+")
WIKI_LINK = re.compile(r"""href=["'](https://[a-z-]+\.wikipedia\.org/wiki/[^"'\s]+)["']""")

Links = dict[str, str]  # Spotify id: Wikipedia URL


class Blocked(Exception):
    """The site has stopped serving us for now."""


# --- Pure pieces --------------------------------------------------------------------------------------------


def find(pattern: re.Pattern[str], page: str) -> str | None:
    """The first capture of pattern in an HTML page, unescaped, or None."""
    m = pattern.search(page)
    return html.unescape(m.group(1)) if m else None


def wiki_link(page: str) -> str | None:
    """The page's Wikipedia article link, if it has one in the shape the database accepts."""
    url = find(WIKI_LINK, page)
    return url if url and WIKI_URL.fullmatch(url) else None


def set_wikipedia(links: Links, sid: str, url: str) -> bool:
    """Store a found link. Never replaces one already found."""
    if sid in links:
        return False
    links[sid] = url
    return True


def from_history(history: Iterable[object], links: Links) -> int:
    """Wikipedia links the 1001 project history already has. Returns how many it added."""
    found = 0
    for h in history:
        album = h.get("album") if isinstance(h, Mapping) else None
        if not isinstance(album, Mapping):
            continue
        sid, url = album.get("spotifyId"), album.get("wikipediaUrl")
        if isinstance(sid, str) and sid and isinstance(url, str) and WIKI_URL.fullmatch(url):
            found += set_wikipedia(links, sid, url)
    return found


def missing(albums: Iterable[Mapping[str, Any]], links: Links) -> list[Mapping[str, Any]]:
    """Albums not yet given a link this run."""
    return [a for a in albums if a.get("spotifyId") and a["spotifyId"] not in links]


def page_todo(albums: Iterable[Mapping[str, Any]], links: Links) -> list[Mapping[str, Any]]:
    """Albums without a link whose 1001 page exists, in a random order so a short run still reaches them all."""
    todo = [a for a in missing(albums, links) if PAGE.fullmatch(a.get("globalReviewsUrl") or "")]
    random.shuffle(todo)
    return todo


def links_sql(links: Mapping[str, str]) -> list[str]:
    """Store each valid Wikipedia link, never replacing one already stored."""
    return [
        f"UPDATE albums SET wikipedia_url = {q(url)} WHERE spotify_id = {q(sid)} AND wikipedia_url IS NULL;"
        for sid, url in sorted(links.items())
        if WIKI_URL.fullmatch(url)
    ]


def wikidata_query(spotify_ids: Iterable[str]) -> str:
    values = " ".join(f'"{i}"' for i in spotify_ids)
    return (
        "SELECT ?sp ?article WHERE { VALUES ?sp { " + values + " } ?item wdt:P2205 ?sp . "
        "?article schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> . }"
    )


def wikidata_links(body: bytes) -> list[tuple[str, str]]:
    """(Spotify id, article URL) pairs from a Wikidata SPARQL JSON response. Raises ValueError if malformed."""
    try:
        rows = json.loads(body)["results"]["bindings"]
        return [(row["sp"]["value"], row["article"]["value"]) for row in rows]
    except (KeyError, TypeError) as e:
        raise ValueError(f"unexpected Wikidata response: {e!r}") from e


# --- Requests -----------------------------------------------------------------------------------------------


class Pacer:
    """The pause between page reads, which doubles (up to MAX_DELAY) whenever the site says slow down."""

    def __init__(self, delay: float = PAGE_DELAY) -> None:
        self.delay = delay

    def slow_down(self) -> None:
        self.delay = min(self.delay * 2, MAX_DELAY)


def fetch_page(
    url: str,
    pacer: Pacer,
    stats: Stats,
    deadline: float | None = None,
    **fetch_options: Any,
) -> str | None:
    """A 1001 album page's HTML, or None if it couldn't be read this time.

    Raises Blocked on 403 or a Retry-After over MAX_WAIT, NotFound if the page doesn't exist, and OutOfTime once
    the deadline has passed. fetch_options go to _common.fetch (tests pass opener, sleep and clock).
    """

    def on_http_error(e: urllib.error.HTTPError) -> str | None:
        if e.code == 403:
            raise Blocked()
        if e.code == 429:
            pacer.slow_down()
            print(f"  429; one page every {pacer.delay:.0f}s from now on", flush=True)
        return None

    try:
        return fetch(
            lambda: urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"}),
            stats=stats,
            label="page",
            parse=lambda body: body.decode("utf-8", "replace"),
            attempts=PAGE_ATTEMPTS,
            backoff=lambda _attempt: pacer.delay * 2,  # after a 429 without Retry-After, or a network error
            max_wait=MAX_WAIT,
            deadline=deadline,
            on_http_error=on_http_error,
            timeout=PAGE_TIMEOUT,
            **fetch_options,
        )
    except WaitTooLong as e:
        raise Blocked(str(e)) from e


def from_wikidata(
    todo: list[Mapping[str, Any]],
    links: Links,
    stats: Stats,
    *,
    sleep: Callable[[float], None] = time.sleep,
    **fetch_options: Any,
) -> int:
    """English Wikipedia articles for Spotify album ids, via Wikidata. Returns how many it found.

    fetch_options go to _common.fetch (tests pass opener).
    """
    ids = [a["spotifyId"] for a in todo if SPOTIFY_ID.fullmatch(a["spotifyId"])]
    found = 0
    for start in range(0, len(ids), WIKIDATA_BATCH):
        if start:
            sleep(WIKIDATA_PAUSE)
        data = urllib.parse.urlencode({"query": wikidata_query(ids[start : start + WIKIDATA_BATCH])}).encode()
        try:
            rows = fetch(
                lambda data=data: urllib.request.Request(
                    WIKIDATA,
                    data=data,
                    headers={
                        "User-Agent": USER_AGENT,
                        "Accept": "application/sparql-results+json",
                        "Content-Type": "application/x-www-form-urlencoded",
                    },
                ),
                stats=stats,
                label="wikidata",
                parse=wikidata_links,
                attempts=2,
                backoff=lambda attempt: 10.0 * (attempt + 1),
                max_wait=MAX_WAIT,
                timeout=WIKIDATA_TIMEOUT,
                sleep=sleep,
                **fetch_options,
            )
        except (NotFound, WaitTooLong) as e:
            print(f"  Wikidata query failed: {e}", flush=True)
            continue
        for sid, url in rows or []:
            if WIKI_URL.fullmatch(url) and set_wikipedia(links, sid, url):
                found += 1
    return found


def from_pages(
    todo: list[Mapping[str, Any]],
    links: Links,
    stats: Stats,
    save: Callable[[Links], None],
    *,
    budget: float = PAGE_BUDGET,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    **fetch_options: Any,
) -> tuple[int, int]:
    """Links read off the 1001 album pages. Returns (pages read, Wikipedia links found)."""
    read = found = 0
    pacer, deadline = Pacer(), clock() + budget
    for i, a in enumerate(todo):
        left = len(todo) - i
        if i:
            if clock() + pacer.delay > deadline:
                print(f"  page budget used up; {left} albums left for next run", flush=True)
                break
            sleep(pacer.delay)
        sid = a["spotifyId"]
        try:
            page = fetch_page(a["globalReviewsUrl"], pacer, stats, deadline, sleep=sleep, clock=clock, **fetch_options)
        except NotFound:
            continue  # the page is gone: nothing to read there
        except Blocked as e:
            reason = str(e) or "HTTP 403"
            print(f"  1001 stopped serving us ({reason}); {left} albums left for next run", flush=True)
            break
        except OutOfTime:
            print(f"  page budget used up; {left} albums left for next run", flush=True)
            break
        if page is None:
            continue
        read += 1
        url = wiki_link(page)
        if url:
            found += set_wikipedia(links, sid, url)
        if read % SAVE_EVERY == 0:
            save(links)
            print(f"  {read} pages read, {found} Wikipedia links found", flush=True)
    return read, found


# --- Run ----------------------------------------------------------------------------------------------------


def main() -> None:
    albums = d1_query(TODO_SQL)
    print(f"{len(albums)} albums without a Wikipedia link", flush=True)
    if not albums:
        return
    history = download_json(PROJECT_URL).get("history") or []
    links: Links = {}
    saved: set[str] = set()
    stats = Stats()

    def save(links: Links) -> None:
        new = {sid: url for sid, url in links.items() if sid not in saved}
        d1_write(links_sql(new))
        saved.update(new)

    try:
        from_history(history, links)
        wanted = {a["spotifyId"] for a in albums}
        links = {sid: url for sid, url in links.items() if sid in wanted}
        todo = missing(albums, links)
        print(f"Project history: {len(links)} links found", flush=True)
        if todo:
            n = from_wikidata(todo, links, stats)
            save(links)
            todo = missing(albums, links)
            print(f"Wikidata: {n} links found; {len(todo)} albums still without one", flush=True)
        pages = page_todo(albums, links)
        if pages:
            read, n = from_pages(pages, links, stats, save)
            print(f"1001 pages: {read} read, {n} links found", flush=True)
    finally:
        save(links)
        print(f"{len(links)}/{len(albums)} albums given a Wikipedia link", flush=True)
        print(f"Responses: {stats.summary()}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # the workflow step is continue-on-error, so failing here flags it without blocking the sync
        print(f"::warning::Link lookup stopped early: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
