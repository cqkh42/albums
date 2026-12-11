"""Add new Mercury Prize shortlists to data/mercury.json, from Wikipedia, with Spotify's best guesses.

    SPOTIFY_CLIENT_ID=... SPOTIFY_CLIENT_SECRET=... python3 scripts/draft_mercury.py [--retry]

Reads the shortlists table in Wikipedia's Mercury Prize article (one row a year, the winner in one cell and the
rest of the shortlist in the next, each "Artist - Album") and adds every album the file doesn't have yet, with
the article's link for it. It also takes the article's winners, so a year's winner arrives the same way.
Nothing already in the file is removed, and a Spotify id already there is never changed.

Each new album gets the Spotify id Wikidata gives for its Wikipedia article (property P2205), else of the
album Spotify's search finds with the same title and artist (editions and a composer before a classical title
set aside), else of the one in its artist's own albums on Spotify, else null. --retry looks again for every
album still without one. For each miss the output lists what Spotify did offer, so the id can be put in by
hand. Without the Spotify variables only Wikidata is asked.

Check the changes before committing them: a guess can be the wrong edition, or the wrong album.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from _common import USER_AGENT, NotFound, Stats, fetch
from fetch_durations import BUDGET, Client, Stop
from mercury import DATA, MIN_ENTRIES, Entry, download_article, dump, load, search, shortlists

WIKIDATA = "https://www.wikidata.org/w/api.php"
BATCH = 50  # titles per Wikidata request, its limit


def article_title(url: str) -> str | None:
    """The English Wikipedia article a link names ("Red_Rice_(album)" -> "Red Rice (album)")."""
    m = re.fullmatch(r"https://en\.wikipedia\.org/wiki/([^#?]+)", url)
    return urllib.parse.unquote(m.group(1)).replace("_", " ") if m else None


def spotify_ids(entities: Mapping[str, Any]) -> dict[str, str]:
    """{English Wikipedia title: Spotify album id} from a wbgetentities response: the first valid P2205 of each."""
    out: dict[str, str] = {}
    for ent in entities.values():
        if not isinstance(ent, Mapping):
            continue
        title = ((ent.get("sitelinks") or {}).get("enwiki") or {}).get("title")
        for claim in (ent.get("claims") or {}).get("P2205") or []:
            value = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value")
            if isinstance(title, str) and isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9]{22}", value):
                out[title] = value
                break
    return out


def from_wikidata(entries: Iterable[Entry], get: Callable[[str], Mapping[str, Any] | None]) -> dict[str, str]:
    """{entry key: Spotify album id} for the entries whose Wikipedia article's Wikidata item has one."""
    by_title: dict[str, list[str]] = {}
    for e in entries:
        title = article_title(e.wikipedia_url or "")
        if title:
            by_title.setdefault(title, []).append(e.key)
    titles = sorted(by_title)
    out: dict[str, str] = {}
    for i in range(0, len(titles), BATCH):
        query = {
            "action": "wbgetentities",
            "sites": "enwiki",
            "titles": "|".join(titles[i : i + BATCH]),
            "props": "claims|sitelinks",
            "sitefilter": "enwiki",
            "format": "json",
            "formatversion": "2",
        }
        body = get(f"{WIKIDATA}?{urllib.parse.urlencode(query)}")
        for title, sid in spotify_ids((body or {}).get("entities") or {}).items():
            for key in by_title.get(title, []):
                out[key] = sid
    return out


def wikidata_get(stats: Stats) -> Callable[[str], Mapping[str, Any] | None]:
    def get(url: str) -> Mapping[str, Any] | None:
        try:
            return fetch(
                lambda: urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}),
                stats=stats,
                label="wikidata",
                parse=json.loads,
                attempts=3,
                backoff=lambda attempt: 10.0 * (attempt + 1),
                max_wait=120,
            )
        except NotFound:
            return None

    return get


def merge(have: list[Entry], article: list[Entry]) -> tuple[list[Entry], list[Entry], list[Entry]]:
    """The file's entries with the article's new ones added (each after the last entry of its year, or at the
    end) and its winners taken: (all of them, the new ones, the ones whose winner flag changed)."""
    out = list(have)
    keys = {e.key: i for i, e in enumerate(out)}
    new: list[Entry] = []
    changed: list[Entry] = []
    for a in article:
        i = keys.get(a.key)
        if i is not None:
            if out[i].winner != a.winner:
                out[i] = dataclasses.replace(out[i], winner=a.winner)
                changed.append(out[i])
            continue
        e = dataclasses.replace(a, spotify=None)
        last = max((j for j, x in enumerate(out) if x.year == e.year), default=None)
        at = len(out) if last is None else last + 1
        out.insert(at, e)
        keys = {x.key: j for j, x in enumerate(out)}
        new.append(e)
    return out, new, changed


def main() -> None:
    retry = "--retry" in sys.argv[1:]
    stats = Stats()
    article = shortlists(download_article(stats))
    if len(article) < MIN_ENTRIES:
        raise RuntimeError(f"only {len(article)} albums read from the article; has its table changed?")
    have = load() if DATA.exists() else []
    entries, new, changed = merge(have, article)
    print(f"{len(article)} albums in the article; {len(new)} new, {len(changed)} with a new winner flag", flush=True)
    for e in changed:
        print(f"  winner flag now {e.winner}: {e.year} {e.artist} - {e.title}", flush=True)

    new_keys = {e.key for e in new}
    todo = [e.key for e in entries if not e.spotify and (retry or e.key in new_keys)]
    index = {e.key: i for i, e in enumerate(entries)}
    wikidata = from_wikidata([entries[index[k]] for k in todo], wikidata_get(stats)) if todo else {}
    for key, sid in wikidata.items():
        e = entries[index[key]]
        entries[index[key]] = dataclasses.replace(e, spotify=sid)
        print(f"  {e.year} {e.artist} - {e.title}: {sid} (from Wikidata)", flush=True)
    print(f"Wikidata had Spotify ids for {len(wikidata)} of {len(todo)}", flush=True)
    todo = [k for k in todo if k not in wikidata]

    cid, secret = os.environ.get("SPOTIFY_CLIENT_ID"), os.environ.get("SPOTIFY_CLIENT_SECRET")
    found = 0
    if todo and not (cid and secret):
        print("SPOTIFY_CLIENT_ID or SPOTIFY_CLIENT_SECRET not set: Spotify not searched", flush=True)
    elif todo:
        client = Client(cid, secret, stats, deadline=time.monotonic() + BUDGET)
        try:
            for key in todo:
                e = entries[index[key]]
                album = search(client.get, e, lambda m: print(m, flush=True))
                if album:
                    entries[index[key]] = dataclasses.replace(e, spotify=album["id"])
                    found += 1
                    print(f"  {e.year} {e.artist} - {e.title}: {album['name']} ({album['id']})", flush=True)
        except Stop as err:
            print(f"Stopped early: {err}", flush=True)
    dump(entries)
    print(f"Searched Spotify for {len(todo)}, found {found}. Responses: {stats.summary()}", flush=True)


if __name__ == "__main__":
    main()
