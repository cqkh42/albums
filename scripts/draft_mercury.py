"""Add new Mercury Prize shortlists to data/mercury.json, from Wikipedia, with Spotify's best guesses.

    SPOTIFY_CLIENT_ID=... SPOTIFY_CLIENT_SECRET=... python3 scripts/draft_mercury.py [--retry]

Reads the shortlists table in Wikipedia's Mercury Prize article (one row a year, the winner in one cell and the
rest of the shortlist in the next, each "Artist - Album") and adds every album the file doesn't have yet, with
the article's link for it. It also takes the article's winners, so a year's winner arrives the same way.
Nothing already in the file is removed, and a Spotify id already there is never changed.

Each new album gets the Spotify id of the album Spotify's search finds with the same title and artist (editions
and a composer before a classical title set aside), else of the one in its artist's own albums on Spotify, else
null. --retry searches again for every album still without one. For each miss the output lists what Spotify
did offer, so the id can be put in by hand. Without the Spotify variables new albums are added with null.

Check the changes before committing them: a guess can be the wrong edition, or the wrong album.
"""

from __future__ import annotations

import dataclasses
import os
import sys
import time

from _common import Stats
from fetch_durations import BUDGET, Client, Stop
from mercury import DATA, MIN_ENTRIES, Entry, download_article, dump, load, search, shortlists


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
    cid, secret = os.environ.get("SPOTIFY_CLIENT_ID"), os.environ.get("SPOTIFY_CLIENT_SECRET")
    found = 0
    if todo and not (cid and secret):
        print("SPOTIFY_CLIENT_ID or SPOTIFY_CLIENT_SECRET not set: added without Spotify ids", flush=True)
    elif todo:
        client = Client(cid, secret, stats, deadline=time.monotonic() + BUDGET)
        index = {e.key: i for i, e in enumerate(entries)}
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
