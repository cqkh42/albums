"""Make D1's `mercury` list match data/mercury.json.

    python3 scripts/sync_mercury.py

Each entry is keyed by album_lists.external_id ("2024-english-teacher-this-could-be-texas") and goes to:
1. the album holding its Spotify id, if it has one: an album already in D1 (most often a 1001 album, so it keeps
   one tile and one rating), else a new album with Spotify's covers and release year. A cover-less album already
   on the list for that entry is given the id instead, keeping any rating;
2. with no Spotify id: the album it's already on the list with, else an album in D1 with the same title and
   artist (written as same_artist() allows), else a new album with no cover (the page shows its title).
An entry whose album changes is moved to the new one; an entry taken out of the file leaves the list. An album
that's left on no list, with no rating, is deleted. Winners and Wikipedia links follow the file.

Spotify is only asked about Spotify ids D1 doesn't have yet, so most weeks it isn't asked at all. Without the
Spotify variables those entries wait, with a warning, and the rest go ahead. Writes go to D1 (live and preview).

MERCURY_RESET=1, allowed only with D1_PREVIEW_ONLY=1, first takes every entry off the preview's list and deletes
the albums only it held (none with a rating), so the whole list is loaded again from scratch.
"""

from __future__ import annotations

import os
import sys
import time
import urllib.parse
from collections.abc import Callable, Mapping
from typing import Any

from _common import NotFound, Stats, d1_query, d1_write, preview_only, q
from fetch_durations import API, BUDGET, Client, Stop
from mercury import LIST, Entry, covers, load, name_key, norm, release_year, same_artist

LIST_ID = f"(SELECT id FROM lists WHERE slug = {q(LIST)})"

# An album left on no list, with no rating and no 1001 rating import, is deleted.
UNUSED = (
    " AND NOT EXISTS (SELECT 1 FROM album_lists o WHERE o.album_id = albums.id)"
    " AND NOT EXISTS (SELECT 1 FROM ratings r WHERE r.album_id = albums.id)"
    " AND NOT EXISTS (SELECT 1 FROM rating_imports i WHERE i.album_id = albums.id)"
)


def drop_if_unused(album: str) -> str:
    return f"DELETE FROM albums WHERE id = {album}{UNUSED};"


def link_sql(album: str, e: Entry) -> list[str]:
    """Take the entry's Wikipedia link for the album, if the album has none."""
    if not e.wikipedia_url:
        return []
    return [f"UPDATE albums SET wikipedia_url = {q(e.wikipedia_url)} WHERE id = {album} AND wikipedia_url IS NULL;"]


def add_sql(album: str, e: Entry) -> list[str]:
    """Put the album (an SQL expression for its id) on the list for the entry."""
    return [
        "INSERT INTO album_lists (album_id, list_id, external_id, year, winner) "
        f"VALUES ({album}, {LIST_ID}, {q(e.key)}, {q(e.year)}, {q(e.winner)}) ON CONFLICT DO NOTHING;",
        *link_sql(album, e),
    ]


def new_album_sql(e: Entry, spotify: Mapping[str, Any] | None) -> tuple[str, list[str]]:
    """Add an album for the entry: (an SQL expression for its id, the statements). The title and artist are the
    file's, without Spotify's "(Remastered 2011)"."""
    if spotify:
        sid = spotify["id"]
        insert = (
            "INSERT INTO albums (spotify_id, title, artist, year, covers) "
            f"VALUES ({q(sid)}, {q(e.title)}, {q(e.artist)}, {q(release_year(spotify))}, {q(covers(spotify))}) "
            "ON CONFLICT (spotify_id) DO NOTHING;"
        )
        return f"(SELECT id FROM albums WHERE spotify_id = {q(sid)})", [insert]
    insert = f"INSERT INTO albums (title, artist) VALUES ({q(e.title)}, {q(e.artist)});"
    album = f"(SELECT max(id) FROM albums WHERE spotify_id IS NULL AND title = {q(e.title)} AND artist = {q(e.artist)})"
    return album, [insert]


def give_spotify_sql(album: int, spotify: Mapping[str, Any]) -> list[str]:
    """Give a cover-less album its Spotify id, covers and (if it has none) release year."""
    return [
        f"UPDATE albums SET spotify_id = {q(spotify['id'])}, covers = {q(covers(spotify))}, "
        f"year = coalesce(year, {q(release_year(spotify))}) WHERE id = {q(album)} AND spotify_id IS NULL;"
    ]


def reset_sql() -> list[str]:
    """Take every entry off the list, and delete the albums only it held, unless rated or rating-imported.
    (Deleting an album takes its list entry with it.)"""
    others = f" AND NOT EXISTS (SELECT 1 FROM album_lists o WHERE o.album_id = albums.id AND o.list_id <> {LIST_ID})"
    return [
        f"DELETE FROM albums WHERE id IN (SELECT album_id FROM album_lists WHERE list_id = {LIST_ID}){others}"
        " AND NOT EXISTS (SELECT 1 FROM ratings r WHERE r.album_id = albums.id)"
        " AND NOT EXISTS (SELECT 1 FROM rating_imports i WHERE i.album_id = albums.id);",
        f"DELETE FROM album_lists WHERE list_id = {LIST_ID};",
    ]


def plan(
    entries: list[Entry],
    albums: list[Mapping[str, Any]],
    on_list: Mapping[str, int],
    spotify_album: Callable[[str], Mapping[str, Any] | None] | None,
) -> tuple[list[str], Stats]:
    """The statements that make the list match the entries, and what they do. albums is every album in D1 (id,
    spotifyId, title, artist); on_list maps the entries already on the list (external_id) to their albums.
    spotify_album fetches an album from Spotify by id (None without the Spotify variables); it may raise Stop,
    which ends the plan with what it has."""
    by_id = {a["id"]: a for a in albums}
    by_spotify: dict[str, int | str] = {a["spotifyId"]: a["id"] for a in albums if a.get("spotifyId")}
    by_name: dict[tuple[str, str], int] = {}
    by_title: dict[str, list[Mapping[str, Any]]] = {}
    for a in albums:
        by_name.setdefault(name_key(a["artist"], a["title"]), a["id"])
        by_title.setdefault(norm(a["title"]), []).append(a)

    def in_d1(e: Entry) -> int | None:
        exact = by_name.get(name_key(e.artist, e.title))
        if exact is not None:
            return exact
        return next((a["id"] for a in by_title.get(norm(e.title), []) if same_artist([a["artist"]], e.artist)), None)

    out: list[str] = []
    counts = Stats()
    keys = {e.key for e in entries}
    for key, album in on_list.items():
        if key not in keys:
            out += [f"DELETE FROM album_lists WHERE list_id = {LIST_ID} AND external_id = {q(key)};"]
            out.append(drop_if_unused(q(album)))
            counts["taken off the list"] += 1
            print(f"  taken off the list: {key}", flush=True)

    taken: set[int | str] = set()  # albums given to an entry in this run: never two entries on one album
    try:
        for e in entries:
            current = on_list.get(e.key)
            target: int | str | None  # an album id, or an SQL expression for one not added yet
            if e.spotify:
                target = by_spotify.get(e.spotify)
                if target is None:
                    if spotify_album is None:
                        counts["waiting: needs the Spotify variables"] += 1
                        print(f"  waiting for Spotify: {e.key}", flush=True)
                        continue
                    try:
                        found = spotify_album(e.spotify)
                    except NotFound:
                        found = None
                    if not found or found.get("id") != e.spotify:
                        counts["skipped: Spotify has no such album"] += 1
                        print(f"::warning::Spotify has no album {e.spotify} ({e.key}); check data/mercury.json")
                        continue
                    if current is not None and not by_id.get(current, {}).get("spotifyId"):
                        out += give_spotify_sql(current, found)
                        target = current
                        counts["given its Spotify id"] += 1
                    else:
                        target, sql = new_album_sql(e, found)
                        out += sql
                        counts["new from Spotify"] += 1
                    by_spotify[e.spotify] = target
            else:
                target = current if current is not None else in_d1(e)
                if target is None:
                    target, sql = new_album_sql(e, None)
                    out += sql
                    counts["new, not on Spotify"] += 1

            if target in taken:
                counts["skipped: its album is another entry's"] += 1
                print(f"::warning::{e.key} matches an album another entry has; check data/mercury.json")
                continue
            taken.add(target)
            album = target if isinstance(target, str) else q(target)
            if current is None:
                out += add_sql(album, e)
                counts["added"] += 1
            elif target != current:
                out.append(
                    f"UPDATE album_lists SET album_id = {album} WHERE list_id = {LIST_ID} AND external_id = {q(e.key)};"
                )
                out.append(drop_if_unused(q(current)))
                out += link_sql(album, e)
                counts["moved to another album"] += 1
            out.append(
                f"UPDATE album_lists SET winner = {q(e.winner)} WHERE list_id = {LIST_ID} AND external_id = {q(e.key)}"
                f" AND winner <> {q(e.winner)};"
            )
    except Stop as err:
        print(f"Stopped early: {err}", flush=True)
    return out, counts


def main() -> None:
    entries = load()
    print(f"{len(entries)} albums in data/mercury.json", flush=True)
    if os.environ.get("MERCURY_RESET") == "1":
        if not preview_only():
            raise RuntimeError("MERCURY_RESET only works with D1_PREVIEW_ONLY=1, on the preview database")
        print("Resetting the Mercury list on albums-preview", flush=True)
        d1_write(reset_sql())

    on_list = {
        r["key"]: r["albumId"]
        for r in d1_query(f"SELECT external_id AS key, album_id AS albumId FROM album_lists WHERE list_id = {LIST_ID}")
    }
    albums = d1_query("SELECT id, spotify_id AS spotifyId, title, artist FROM albums")
    cid, secret = os.environ.get("SPOTIFY_CLIENT_ID"), os.environ.get("SPOTIFY_CLIENT_SECRET")
    stats = Stats()
    spotify_album = None
    if cid and secret:
        client = Client(cid, secret, stats, deadline=time.monotonic() + BUDGET)

        def spotify_album(sid: str) -> Mapping[str, Any] | None:
            album = client.get(f"{API}/albums/{urllib.parse.quote(sid)}")
            if album is None:
                raise Stop("Spotify can't be asked right now")
            return album

    statements, counts = plan(entries, albums, on_list, spotify_album)
    d1_write(statements)
    print(f"Changes: {counts.summary()}", flush=True)
    if stats:
        print(f"Responses: {stats.summary()}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # the workflow step is continue-on-error, so failing here flags it without blocking the sync
        print(f"::warning::Mercury Prize sync stopped early: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
