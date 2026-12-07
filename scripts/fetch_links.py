"""Fill data/album-links.json with each album's Wikipedia link.

    python3 scripts/fetch_links.py

The 1001 stats pool has no Wikipedia link, and the project history only has one for albums already
generated. For every album in data/albums-stats.json still without a Wikipedia link (new albums, and ones
not found before), this looks in three places, cheapest first:

1. the project history (no request at all);
2. Wikidata, in bulk: albums whose Wikidata item carries their Spotify album ID (P2205) and has an English
   Wikipedia article, a few hundred albums per query;
3. the album's public page on 1001albumsgenerator.com, which links to Wikipedia. The site rate-limits hard
   (it answered 429 then 403 to 4 parallel requests), so pages are read one at a time, slowing down on 429,
   stopping for the run on 403 (blocked) or a very long Retry-After, and stopping after PAGE_BUDGET.
   Whatever isn't reached is tried again next run.

album-links.json maps a Spotify id to {"wikipedia": url} once a link is found. An album whose page was read
but had no Wikipedia link (or no longer exists) gets {"checked": "YYYY-MM-DD"} instead, and its page isn't
read again for RECHECK_AFTER (Wikidata, being cheap, is still asked every run). When an album's Spotify id
changes upstream, its entry moves to the new id.

The script saves as it goes (atomically) and never fails the sync. The weekly workflow commits the file.
"""

from __future__ import annotations

import datetime as dt
import html
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from _common import (
    CHECKED,
    DATA,
    LINKS_FILE,
    PROJECT_FILE,
    STATS_FILE,
    WIKI_URL,
    NotFound,
    OutOfTime,
    Stats,
    WaitTooLong,
    atomic_write_json,
    checked_on,
    committed_albums,
    fetch,
    follow_renames,
    load_json,
    recently_checked,
    renamed_spotify_ids,
)

USER_AGENT = "album-links-sync/1.0 (weekly GitHub Actions job; https://github.com/cqkh42/albums)"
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
SPOTIFY_ID = re.compile(r"[0-9A-Za-z]{22}")
PAGE = re.compile(r"https://1001albumsgenerator\.com/albums/[^/?#]+/[^/?#]+")
WIKI_LINK = re.compile(r"""href=["'](https://[a-z-]+\.wikipedia\.org/wiki/[^"'\s]+)["']""")

Links = dict[str, dict[str, str]]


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


def normalize(raw: Mapping[str, Any]) -> Links:
    """Only the parts of album-links.json still in use: a valid Wikipedia link, else a valid "checked" date.

    Drops the retired Apple Music links and anything unreadable.
    """
    links: Links = {}
    for sid, entry in raw.items():
        if not isinstance(entry, Mapping):
            continue
        wiki = entry.get("wikipedia")
        if isinstance(wiki, str) and WIKI_URL.fullmatch(wiki):
            links[sid] = {"wikipedia": wiki}
        elif (when := checked_on(entry)) is not None:
            links[sid] = {CHECKED: when.isoformat()}
    return links


def set_wikipedia(links: Links, sid: str, url: str) -> bool:
    """Store a found link, replacing any "checked" marker. Never replaces a link already stored."""
    if "wikipedia" in links.get(sid, {}):
        return False
    links[sid] = {"wikipedia": url}
    return True


def mark_checked(links: Links, sid: str, today: dt.date) -> None:
    if "wikipedia" not in links.get(sid, {}):
        links[sid] = {CHECKED: today.isoformat()}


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
    """Albums in the pool without a Wikipedia link."""
    return [a for a in albums if a.get("spotifyId") and "wikipedia" not in links.get(a["spotifyId"], {})]


def page_todo(albums: Iterable[Mapping[str, Any]], links: Links, today: dt.date) -> list[Mapping[str, Any]]:
    """Albums without a link whose 1001 page exists and wasn't read lately."""
    return [
        a
        for a in missing(albums, links)
        if PAGE.fullmatch(a.get("globalReviewsUrl") or "") and not recently_checked(links.get(a["spotifyId"]), today)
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
    today: dt.date,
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
            mark_checked(links, sid, today)  # the page is gone: nothing to read there
            continue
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
        else:
            mark_checked(links, sid, today)
        if read % SAVE_EVERY == 0:
            save(links)
            print(f"  {read} pages read, {found} Wikipedia links found", flush=True)
    return read, found


# --- Run ----------------------------------------------------------------------------------------------------


def main() -> None:
    stats_path, links_path = DATA / STATS_FILE, DATA / LINKS_FILE
    albums = load_json(stats_path)["albums"]
    history = (load_json(DATA / PROJECT_FILE, {}) or {}).get("history") or []
    links = normalize(load_json(links_path, {}))
    today = dt.date.today()
    stats = Stats()

    def save(links: Links) -> None:
        atomic_write_json(links_path, links)

    moved = follow_renames(links, renamed_spotify_ids(committed_albums(stats_path), albums))
    if moved:
        print(f"{moved} entries moved to their album's new Spotify id", flush=True)
    from_history(history, links)
    todo = missing(albums, links)
    print(f"{len(albums)} albums; {len(todo)} without a Wikipedia link", flush=True)
    try:
        if todo:
            n = from_wikidata(todo, links, stats)
            save(links)
            todo = missing(albums, links)
            print(f"Wikidata: {n} links found; {len(todo)} albums still without one", flush=True)
        pages = page_todo(albums, links, today)
        resting = sum(recently_checked(links.get(a["spotifyId"]), today) for a in todo)
        if resting:
            print(f"{resting} of them had no link on their 1001 page lately; their pages wait till later", flush=True)
        if pages:
            read, n = from_pages(pages, links, stats, today, save)
            print(f"1001 pages: {read} read, {n} links found", flush=True)
    finally:
        save(links)
        have = len(albums) - len(missing(albums, links))
        print(f"{have}/{len(albums)} albums now have a Wikipedia link", flush=True)
        print(f"Responses: {stats.summary()}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # the workflow step is continue-on-error, so failing here flags it without blocking the sync
        print(f"::warning::Link lookup stopped early: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
