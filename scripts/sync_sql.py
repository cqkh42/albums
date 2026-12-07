"""Write SQL that syncs the 1001 snapshots in data/ into D1.

    python3 scripts/sync_sql.py            # writes seed/albums.sql and seed/ratings.sql
    npx wrangler d1 execute albums --remote --file seed/albums.sql
    npx wrangler d1 execute albums --remote --file seed/ratings.sql

The weekly workflow (.github/workflows/sync-1001.yml) does exactly this. Both files are safe to re-run. D1 runs
each file as one transaction, so a single failing statement undoes the whole file: everything written here is
checked first against the CHECK constraints and unique indexes it could trip.

albums.sql, in order:
1. Re-keys albums whose Spotify id changed upstream. 1001 keeps an album's id (album_lists.external_id) when
   its Spotify id changes, so the album found by that id takes the new Spotify id and keeps its own id, and
   with it its rating, links and running time. If another album already holds the new Spotify id, both are
   left as they are.
2. Takes albums that have left the 1001 pool off the 1001albums list (the album and any rating stay).
3. Upserts every album by Spotify id, with its 1001 stats. An album the albums table would refuse is skipped
   with a warning (it stays on the list, unchanged), so one bad row can't fail the sync.
4. Stores Wikipedia links from data/album-links.json (see fetch_links.py), never clearing one.
5. Stores running times from data/album-durations.json (see fetch_durations.py), never clearing one.

ratings.sql copies in each 1001 rating once: only for an album with no rating and no earlier import
(rating_imports), then records the import. So a rating made on the site always wins, and a rating cleared on
the site stays cleared.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import math
import pathlib
import re
from collections.abc import Iterable, Mapping
from typing import Any

from _common import (
    DATA,
    DURATIONS_FILE,
    LINKS_FILE,
    PROJECT_FILE,
    SEED,
    STATS_FILE,
    WIKI_URL,
    atomic_write_text,
    committed_albums,
    load_json,
    renamed_spotify_ids,
)

LIST = "1001albums"
# The pool has ~1100 albums; a short snapshot is a bad fetch, not a hundred albums leaving at once.
MIN_POOL_SIZE = 1000
# The ranges the CHECK constraints allow.
YEAR_RANGE = range(1900, 2101)  # albums_year_range
MIN_AVERAGE_RATING, MAX_AVERAGE_RATING = 0, 5  # album_lists_average_rating_range
RATING_RANGE = range(1, 6)  # ratings_rating_range
RATED_AT = re.compile(r"\d{4}-\d{2}-\d{2}T.*Z")  # ratings_rated_at_iso
MAX_WARNINGS = 20  # problems printed one by one; past this they're only counted
# C0 control characters and DEL, apart from tab, newline and carriage return: never wanted in a title,
# and NUL cuts a string short in some SQLite tooling.
CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

Album = Mapping[str, Any]


# --- Values -------------------------------------------------------------------------------------------------


def clean_text(s: str) -> str:
    return CONTROL_CHARS.sub("", s)


def q(v: object) -> str:
    """Quote a value as an SQL literal. Lists and dicts become JSON text. Refuses NaN and infinities."""
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if not math.isfinite(v):
            raise ValueError(f"{v!r} has no SQL literal")
        return repr(v)
    if not isinstance(v, str):
        v = json.dumps(v, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return "'" + clean_text(v).replace("'", "''") + "'"


def year(album: Album) -> int | None:
    y = str(album.get("releaseDate") or "")[:4]
    return int(y) if y.isdigit() else None


def _dimension(v: object) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else None


def covers(album: Album) -> list[dict[str, Any]]:
    """The album's cover images, largest first. A missing or unusable width or height is stored as null."""
    images = [
        {"url": i["url"], "width": _dimension(i.get("width")), "height": _dimension(i.get("height"))}
        for i in album.get("images") or []
        if isinstance(i, Mapping) and _is_text(i.get("url"))
    ]
    return sorted(images, key=lambda i: -(i["width"] or 0))


def _is_number(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _is_text(v: object) -> bool:
    return isinstance(v, str) and bool(clean_text(v).strip())


def validate(album: Album) -> str | None:
    """Why the albums or album_lists tables would refuse this album, or None if they'd take it."""
    for key in ("id", "spotifyId", "name", "artist"):
        if not _is_text(album.get(key)):
            return f"{key} is missing or blank"
    y = year(album)
    if y is not None and y not in YEAR_RANGE:
        return f"year {y} is outside {YEAR_RANGE.start}-{YEAR_RANGE.stop - 1}"
    for key in ("genres", "styles"):
        v = album.get(key)
        if v is not None and not (isinstance(v, list) and all(isinstance(s, str) for s in v)):
            return f"{key} is not a list of strings"
    images = album.get("images")
    if images is not None and not isinstance(images, list):
        return "images is not a list"
    votes = album.get("votes")
    if votes is not None and not (isinstance(votes, int) and not isinstance(votes, bool) and votes >= 0):
        return f"votes {votes!r} is not a whole number >= 0"
    avg = album.get("averageRating")
    if avg is not None and not (_is_number(avg) and MIN_AVERAGE_RATING <= avg <= MAX_AVERAGE_RATING):
        return f"averageRating {avg!r} is not a number from {MIN_AVERAGE_RATING} to {MAX_AVERAGE_RATING}"
    score = album.get("controversialScore")
    if score is not None and not _is_number(score):
        return f"controversialScore {score!r} is not a finite number"
    url = album.get("globalReviewsUrl")
    if url is not None and not isinstance(url, str):
        return "globalReviewsUrl is not text"
    return None


def partition(albums: Iterable[object]) -> tuple[list[Album], list[str]]:
    """(the albums the sync can write, one line for each album it must skip, saying why).

    A second album with the same 1001 id or Spotify id as an earlier one is skipped too: writing both would
    point one album row, or one list entry, at two albums.
    """
    good: list[Album] = []
    problems: list[str] = []
    seen_ids: set[str] = set()
    seen_spotify_ids: set[str] = set()
    for i, a in enumerate(albums):
        if not isinstance(a, Mapping):
            problems.append(f"album #{i}: not an object")
            continue
        reason = validate(a)
        if reason is None and a["id"] in seen_ids:
            reason = "an earlier album has the same 1001 id"
        if reason is None and a["spotifyId"] in seen_spotify_ids:
            reason = "an earlier album has the same Spotify id"
        if reason is not None:
            problems.append(f"album #{i} ({a.get('id')!r}, {a.get('name')!r}): {reason}")
            continue
        seen_ids.add(a["id"])
        seen_spotify_ids.add(a["spotifyId"])
        good.append(a)
    return good, problems


def identified(albums: Iterable[object]) -> list[Album]:
    """The albums with a 1001 id and a Spotify id, valid or not, less repeats (the first of each id counts).

    That's enough to follow a change of Spotify id and to keep the album on the list, even in a week when the
    rest of its row is bad.
    """
    out: list[Album] = []
    seen_ids: set[str] = set()
    seen_spotify_ids: set[str] = set()
    for a in albums:
        if not (isinstance(a, Mapping) and _is_text(a.get("id")) and _is_text(a.get("spotifyId"))):
            continue
        if a["id"] in seen_ids or a["spotifyId"] in seen_spotify_ids:
            continue
        seen_ids.add(a["id"])
        seen_spotify_ids.add(a["spotifyId"])
        out.append(a)
    return out


# --- SQL ----------------------------------------------------------------------------------------------------

LIST_ID = f"(SELECT id FROM lists WHERE slug = {q(LIST)})"
# The stats a list entry takes from the snapshot.
LIST_STATS = (
    "url = excluded.url, votes = excluded.votes, average_rating = excluded.average_rating,"
    " controversial_score = excluded.controversial_score"
)


def rekey_sql(album: Album) -> str:
    """Give the album listed under this 1001 id the snapshot's Spotify id, unless another album already has it."""
    sid = q(album["spotifyId"])
    return (
        f"UPDATE albums SET spotify_id = {sid} "
        f"WHERE id = (SELECT album_id FROM album_lists WHERE list_id = {LIST_ID} AND external_id = {q(album['id'])}) "
        f"AND spotify_id IS NOT {sid} AND NOT EXISTS (SELECT 1 FROM albums WHERE spotify_id = {sid});"
    )


def upsert_album_sql(album: Album) -> str:
    values = (
        album["spotifyId"],
        album["name"],
        album["artist"],
        year(album),
        album.get("genres") or [],
        album.get("styles") or [],
        covers(album),
    )
    return (
        "INSERT INTO albums (spotify_id, title, artist, year, genres, styles, covers) VALUES ("
        + ", ".join(q(v) for v in values)
        + ") ON CONFLICT (spotify_id) DO UPDATE SET title = excluded.title, artist = excluded.artist,"
        " year = excluded.year, genres = excluded.genres, styles = excluded.styles, covers = excluded.covers;"
    )


def upsert_list_entry_sql(album: Album) -> str:
    """Put the album on the 1001 list with its stats, without ever tripping the unique (list_id, external_id).

    On the album's own entry (album_id, list_id) the stats are updated, and the 1001 id too unless another entry
    already has it. An insert that would reuse another album's 1001 id (list_id, external_id) changes nothing.
    """
    return (
        "INSERT INTO album_lists (album_id, list_id, external_id, url, votes, average_rating, controversial_score) "
        f"SELECT a.id, l.id, {q(album['id'])}, {q(album.get('globalReviewsUrl'))}, {q(album.get('votes'))}, "
        f"{q(album.get('averageRating'))}, {q(album.get('controversialScore'))} "
        f"FROM albums a, lists l WHERE a.spotify_id = {q(album['spotifyId'])} AND l.slug = {q(LIST)} "
        "ON CONFLICT (album_id, list_id) DO UPDATE SET external_id = CASE WHEN EXISTS (SELECT 1 FROM album_lists o "
        "WHERE o.list_id = excluded.list_id AND o.external_id = excluded.external_id "
        "AND o.album_id <> excluded.album_id) THEN album_lists.external_id ELSE excluded.external_id END, "
        f"{LIST_STATS} "
        f"ON CONFLICT (list_id, external_id) DO UPDATE SET {LIST_STATS} "
        "WHERE album_lists.album_id = excluded.album_id;"
    )


def leave_list_sql(pool: Iterable[str]) -> str:
    """Take every album whose Spotify id isn't in the pool off the 1001 list."""
    keep = ", ".join(q(sid) for sid in pool)
    return (
        f"DELETE FROM album_lists WHERE list_id = {LIST_ID} "
        f"AND album_id IN (SELECT id FROM albums WHERE spotify_id IS NULL OR spotify_id NOT IN ({keep}));"
    )


def albums_sql(good: Iterable[Album], pool: Iterable[Album]) -> list[str]:
    """Steps 1-3 of albums.sql. good is what partition() passed; pool is identified(snapshot)."""
    pool = list(pool)
    out = ["-- 1. Albums whose Spotify id changed upstream take the new id, unless another album holds it."]
    out += [rekey_sql(a) for a in pool]
    out.append("-- 2. Albums that left the pool leave the 1001 list, but the albums and their ratings stay.")
    out.append(leave_list_sql(sorted(a["spotifyId"] for a in pool)))
    out.append("-- 3. Every album, and its 1001 stats.")
    for a in good:
        out += [upsert_album_sql(a), upsert_list_entry_sql(a)]
    return out


def links_sql(links: Mapping[str, Any]) -> list[str]:
    """Store each valid Wikipedia link. Never clears one: an entry without a link, or with junk, is skipped."""
    out = ["-- 4. Wikipedia links."]
    for sid, entry in sorted(links.items()):
        wiki = entry.get("wikipedia") if isinstance(entry, Mapping) else None
        if isinstance(wiki, str) and WIKI_URL.fullmatch(wiki):
            out.append(f"UPDATE albums SET wikipedia_url = {q(wiki)} WHERE spotify_id = {q(sid)};")
    return out


def durations_sql(durations: Mapping[str, Any]) -> list[str]:
    """Store each known running time. An entry that only records a lookup that found nothing is skipped."""
    out = ["-- 5. Running times."]
    out += [
        f"UPDATE albums SET duration_ms = {q(ms)} WHERE spotify_id = {q(sid)};"
        for sid, ms in sorted(durations.items())
        if isinstance(ms, int) and not isinstance(ms, bool) and ms > 0
    ]
    return out


def history_ratings(history: Iterable[object]) -> tuple[dict[str, tuple[int, str]], list[str]]:
    """({Spotify id: (rating, rated_at)} for each rated album in the 1001 history, problems).

    Unrated and "did-not-listen" entries aren't ratings and are passed over quietly.
    """
    found: dict[str, tuple[int, str]] = {}
    problems: list[str] = []
    for i, h in enumerate(history):
        r = h.get("rating") if isinstance(h, Mapping) else None
        if not isinstance(r, int) or isinstance(r, bool):
            continue
        album = h.get("album")
        sid = album.get("spotifyId") if isinstance(album, Mapping) else None
        # 1001 records when an album was generated, not when it was rated; it's the closest date it has.
        rated_at = h.get("generatedAt")
        if not _is_text(sid):
            problems.append(f"rating #{i}: no Spotify id")
        elif r not in RATING_RANGE:
            problems.append(f"rating #{i} ({sid}): {r} is outside {RATING_RANGE.start}-{RATING_RANGE.stop - 1}")
        elif not (isinstance(rated_at, str) and RATED_AT.fullmatch(rated_at)):
            problems.append(f"rating #{i} ({sid}): generatedAt {rated_at!r} is not an ISO time in UTC")
        else:
            found.setdefault(sid, (r, rated_at))
    return found, problems


def ratings_sql(ratings: Mapping[str, tuple[int, str]]) -> list[str]:
    """Copy each rating in once, then record that it was, so it's never copied in again."""
    out = ["-- 1001 ratings, for albums with no rating that have never had one copied in."]
    for sid, (rating, rated_at) in sorted(ratings.items()):
        out.append(
            "INSERT INTO ratings (album_id, rating, favourite, rated_at) "
            f"SELECT id, {q(rating)}, 0, {q(rated_at)} FROM albums WHERE spotify_id = {q(sid)} "
            "AND NOT EXISTS (SELECT 1 FROM rating_imports i WHERE i.album_id = albums.id) "
            "ON CONFLICT (album_id) DO NOTHING;"
        )
    out.append("-- From now on each of these counts as imported, whether its rating was copied in or not.")
    out += [
        f"INSERT OR IGNORE INTO rating_imports (album_id) SELECT id FROM albums WHERE spotify_id = {q(sid)};"
        for sid in sorted(ratings)
    ]
    return out


# --- Reporting and files ------------------------------------------------------------------------------------


def warn(problems: list[str], what: str) -> None:
    """Print problems as GitHub Actions warnings: the first MAX_WARNINGS one by one, then a count."""
    for p in problems[:MAX_WARNINGS]:
        print(f"::warning::Skipped {p}")
    if len(problems) > MAX_WARNINGS:
        print(f"::warning::Skipped {len(problems) - MAX_WARNINGS} more {what}")


@dataclasses.dataclass
class Sync:
    """The two SQL files for one snapshot, and what had to be left out of them."""

    albums_sql: list[str]
    ratings_sql: list[str]
    albums: int  # albums written
    skipped: list[str]  # albums left out, and why
    ratings: int  # rated albums in the history
    skipped_ratings: list[str]  # ratings left out, and why


def build(albums: list[object], history: list[object], links: Mapping[str, Any], durations: Mapping[str, Any]) -> Sync:
    """The SQL for a snapshot. Doesn't check the pool's size: main() does, before anything is built."""
    good, skipped = partition(albums)
    ratings, skipped_ratings = history_ratings(history)
    return Sync(
        albums_sql=albums_sql(good, identified(albums)) + links_sql(links) + durations_sql(durations),
        ratings_sql=ratings_sql(ratings),
        albums=len(good),
        skipped=skipped,
        ratings=len(ratings),
        skipped_ratings=skipped_ratings,
    )


def write_sql(path: pathlib.Path, title: str, statements: list[str]) -> None:
    head = f"-- {title}\n-- Written by scripts/sync_sql.py on {dt.date.today().isoformat()}, and is safe to re-run.\n"
    atomic_write_text(path, head + "\n".join(statements) + "\n")


def main(data: pathlib.Path = DATA, out: pathlib.Path = SEED) -> None:
    albums = load_json(data / STATS_FILE)["albums"]
    history = load_json(data / PROJECT_FILE)["history"]
    links = load_json(data / LINKS_FILE, {})
    durations = load_json(data / DURATIONS_FILE, {})

    pool = len(identified(albums))
    if pool < MIN_POOL_SIZE:
        raise SystemExit(f"Only {pool} albums in the snapshot (expected {MIN_POOL_SIZE}+); refusing to sync")
    for old, new in sorted(renamed_spotify_ids(committed_albums(data / STATS_FILE), albums).items()):
        print(f"::notice::Spotify id changed upstream: {old} -> {new}; the album takes the new id")
    sync = build(albums, history, links, durations)
    warn(sync.skipped, "albums")
    warn(sync.skipped_ratings, "ratings")

    out.mkdir(exist_ok=True)
    write_sql(out / "albums.sql", "Albums, 1001 stats, Wikipedia links and running times", sync.albums_sql)
    write_sql(out / "ratings.sql", "1001 ratings, each copied in once", sync.ratings_sql)
    print(
        f"Wrote {out / 'albums.sql'} ({sync.albums} albums, {len(sync.skipped)} skipped) and "
        f"{out / 'ratings.sql'} ({sync.ratings} rated albums, {len(sync.skipped_ratings)} skipped)"
    )


if __name__ == "__main__":
    main()
