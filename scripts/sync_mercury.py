"""Put every Mercury Prize shortlist (1992 on) into D1, as the `mercury` list.

    SPOTIFY_CLIENT_ID=... SPOTIFY_CLIENT_SECRET=... python3 scripts/sync_mercury.py

The shortlists come from the table in Wikipedia's Mercury Prize article: one row a year, with the winner in
one cell and the rest of the shortlist in the next, each written "Artist - Album" (with an en dash). Each
entry on the list keeps its prize year and whether it won (album_lists.year and .winner), keyed by
album_lists.external_id ("2024-english-teacher-this-could-be-texas"), so a run only works on entries it hasn't
stored yet. A new September shortlist turns up by itself.

A new entry is matched to an album in this order:
1. an album already in D1 with the same title and artist (most often a 1001 album), so it keeps one tile and
   one rating. The artist may be written differently, as same_artist() allows ("Roni Size & Reprazent" for a
   1001 "Roni Size");
2. a Spotify search (up to three calls: artist and title, then both as plain words, then the title alone).
   An album already holding that Spotify id is used; otherwise a new album is added with Spotify's covers and
   release year. The title and artist stay as Wikipedia writes them, without Spotify's "(Remastered 2011)";
3. otherwise a new album with no Spotify id or cover: the page shows its title instead.

The Wikipedia article's own link for the album fills in albums.wikipedia_url where it's empty. Running times
come later, from fetch_durations.py, as for every album.

Writes go straight to D1 (live and preview) as it goes. Without the Spotify variables it does nothing. A
Spotify error or a long pause stops the run, and the entries it didn't reach are tried again next run. For an
entry Spotify doesn't match, the log shows what Spotify did return, so a miss can be put right.

MERCURY_RESET=1, allowed only with D1_PREVIEW_ONLY=1, first takes every entry off the preview's list and deletes
the albums only it held (none with a rating), so the whole list is matched again from scratch.
"""

from __future__ import annotations

import dataclasses
import html.parser
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from _common import USER_AGENT, NotFound, Stats, d1_query, d1_write, fetch, preview_only, q
from fetch_durations import API, BUDGET, Client, Stop

LIST = "mercury"
ARTICLE = "https://en.wikipedia.org/w/api.php?action=parse&page=Mercury_Prize&prop=text&format=json&formatversion=2"
WIKI = "https://en.wikipedia.org"
FIRST_YEAR = 1992
# About 12 albums a year since 1992; far fewer means the table changed shape and the parse went wrong.
MIN_ENTRIES = 300
SAVE_EVERY = 25  # entries
LIST_ID = f"(SELECT id FROM lists WHERE slug = {q(LIST)})"
DASH = re.compile("\\s+[\u2013\u2014]\\s+")  # "Artist - Album": an en dash, now and then an em dash


@dataclasses.dataclass(frozen=True)
class Entry:
    year: int
    artist: str
    title: str
    winner: bool
    wikipedia_url: str | None = None

    @property
    def key(self) -> str:
        """album_lists.external_id: the year, artist and title, as one slug."""
        return "-".join(s for s in (str(self.year), slug(self.artist), slug(self.title)) if s)


# --- Names --------------------------------------------------------------------------------------------------


def slug(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = s.replace("&", " and ").replace("+", " and ")
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


# Spotify's edition notes: "(Remastered 2011)", "[Deluxe Edition]", " - 2009 Remaster".
EDITION = re.compile(
    r"\s*(?:[(\[][^)\]]*(?:remaster|edition|deluxe|expanded|version|anniversary|bonus)[^)\]]*[)\]]"
    r"|\s-\s.*(?:remaster|edition|deluxe|expanded|version|anniversary).*)$",
    re.IGNORECASE,
)


def norm(s: str, *, artist: bool = False) -> str:
    """An artist or title for comparing: case, accents, punctuation, "&", a leading "The" (artists) and an
    edition note (titles) set aside."""
    if not artist:
        s = EDITION.sub("", s)
    raw = s.strip().casefold()
    s = slug(s)
    s = re.sub(r"^the-", "", s) if artist else re.sub(r"\bpart\b", "pt", s)
    # A name of symbols alone ("÷") has no slug: compare it as written.
    return s.replace("-", "") or raw


def same(a: str, b: str, *, artist: bool = False) -> bool:
    return bool(norm(a, artist=artist)) and norm(a, artist=artist) == norm(b, artist=artist)


def same_artist(names: list[str], artist: str) -> bool:
    """Whether Spotify's artists for an album are the entry's artist. Lenient, since the title must match too:
    one of them, all of them together ("Roni Size", "Reprazent" for "Roni Size & Reprazent"), or one name
    inside the other ("The London Suede" for "Suede", "King Creosote" for "King Creosote & Jon Hopkins")."""
    want = norm(artist, artist=True).replace("and", "").replace("with", "")
    joined = "".join(norm(n, artist=True) for n in names).replace("and", "").replace("with", "")
    if want and want == joined:
        return True
    for n in names:
        got = norm(n, artist=True)
        if len(got) >= 4 and len(want) >= 4 and (got in want or want in got):
            return True
    return False


def name_key(artist: str, title: str) -> tuple[str, str]:
    return norm(artist, artist=True), norm(title)


# --- Wikipedia ----------------------------------------------------------------------------------------------


class _Table(html.parser.HTMLParser):
    """Rows of the article's tables, as cells of items. An item is a run of text between <li>, <br> or ";",
    with the first wiki link in its <i> (the album's article). Footnote markers and styles are left out."""

    SKIP = frozenset({"sup", "style", "script"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[list[tuple[str, str | None]]]] = []
        self.cell: list[tuple[str, str | None]] | None = None
        self.text: list[str] = []
        self.link: str | None = None
        self.italic = 0
        self.skip = 0

    def _end_item(self) -> None:
        if self.cell is not None:
            t = re.sub(r"\s+", " ", "".join(self.text)).strip(" ;,")
            if t:
                self.cell.append((t, self.link))
        self.text, self.link = [], None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP:
            self.skip += 1
        elif tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th") and self.rows:
            self._end_item()
            self.cell = []
            self.rows[-1].append(self.cell)
        elif tag in ("li", "br"):
            self._end_item()
        elif tag == "i":
            self.italic += 1
        elif tag == "a" and self.italic and self.link is None:
            href = dict(attrs).get("href") or ""
            if href.startswith("/wiki/") and ":" not in href[6:]:
                self.link = WIKI + href.split("#")[0]

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in ("td", "th", "li", "tr"):
            self._end_item()
            if tag in ("td", "th", "tr"):
                self.cell = None
        elif tag == "i":
            self.italic = max(0, self.italic - 1)

    def handle_data(self, data: str) -> None:
        if self.skip or self.cell is None:
            return
        # A semicolon also ends an item: some years run the shortlist together as "A - X; B - Y".
        parts = data.split(";")
        for i, part in enumerate(parts):
            if i:
                self._end_item()
            self.text.append(part)


def entry(item: tuple[str, str | None], year: int, winner: bool) -> Entry | None:
    text, link = item
    parts = DASH.split(text, maxsplit=1)
    if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
        return None
    # "Gorillaz (nomination withdrawn at the request of the band)": keep the album, drop the note.
    title = re.sub(r"\s*\((?:nomination )?withdrawn[^)]*\)$", "", parts[1].strip(), flags=re.IGNORECASE)
    return Entry(year, parts[0].strip(), title, winner, link)


def shortlists(page: str) -> list[Entry]:
    """Every shortlisted album in the article's HTML: rows whose first cell is a year, winner in the second
    cell, the rest of the shortlist in the third."""
    t = _Table()
    t.feed(page)
    t.close()
    out: list[Entry] = []
    seen: set[str] = set()
    for row in t.rows:
        if len(row) < 3 or not row[0]:
            continue
        m = re.match(r"(\d{4})\b", row[0][0][0])
        if not m or int(m.group(1)) < FIRST_YEAR:
            continue
        year = int(m.group(1))
        for cell, winner in ((row[1], True), (row[2], False)):
            for item in cell:
                e = entry(item, year, winner)
                if e and e.key not in seen:
                    seen.add(e.key)
                    out.append(e)
    return out


def download_article(stats: Stats) -> str:
    body = fetch(
        lambda: urllib.request.Request(ARTICLE, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}),
        stats=stats,
        label="wikipedia",
        parse=json.loads,
        attempts=3,
        backoff=lambda attempt: 10.0 * (attempt + 1),
        max_wait=120,
    )
    page = body.get("parse", {}).get("text") if isinstance(body, Mapping) else None
    if not isinstance(page, str):
        raise RuntimeError("Couldn't download the Mercury Prize article")
    return page


# --- Spotify ------------------------------------------------------------------------------------------------


def pick(results: Iterable[Any], e: Entry) -> Mapping[str, Any] | None:
    """Spotify's best album for the entry: the first with the same title and one of the same artists."""
    for a in results:
        if not isinstance(a, Mapping) or not isinstance(a.get("id"), str) or not isinstance(a.get("name"), str):
            continue
        artists = [x.get("name") or "" for x in a.get("artists") or [] if isinstance(x, Mapping)]
        if same(a["name"], e.title) and same_artist(artists, e.artist):
            return a
    return None


def describe(a: Any) -> str:
    """A Spotify album as the log shows it: "Title" by Artist, Artist (year)."""
    if not isinstance(a, Mapping):
        return "?"
    artists = ", ".join(x.get("name") or "?" for x in a.get("artists") or [] if isinstance(x, Mapping))
    year = release_year(a)
    return f'"{a.get("name")}" by {artists or "?"}' + (f" ({year})" if year else "")


def search(
    get: Callable[[str], Mapping[str, Any] | None], e: Entry, log: Callable[[str], None] = print
) -> Mapping[str, Any] | None:
    """The entry's album on Spotify, or None. Raises Stop if Spotify can't be asked right now. When nothing
    matches, logs the albums Spotify offered for each query, so the miss can be looked into."""
    seen: list[str] = []
    queries = (f'album:"{e.title}" artist:"{e.artist}"', f"{e.artist} {e.title}", f'album:"{e.title}"')
    for query in queries:
        url = f"{API}/search?" + urllib.parse.urlencode({"q": query, "type": "album", "limit": 10})
        try:
            body = get(url)
        except NotFound:
            seen.append(f"    {query}: not found")
            continue
        if body is None:
            raise Stop("Spotify search failed")
        items = (body.get("albums") or {}).get("items") or []
        found = pick(items, e)
        if found:
            return found
        offered = "; ".join(describe(a) for a in items[:5]) or "nothing"
        seen.append(f"    {query}: {offered}")
    log(f"  no Spotify match for {e.year} {e.artist} - {e.title}. Spotify offered:\n" + "\n".join(seen))
    return None


def covers(album: Mapping[str, Any]) -> list[dict[str, Any]]:
    imgs = [i for i in album.get("images") or [] if isinstance(i, Mapping) and isinstance(i.get("url"), str)]
    out = [{"url": i["url"], "width": i.get("width"), "height": i.get("height")} for i in imgs]
    return sorted(out, key=lambda i: -(i["width"] or 0))


def release_year(album: Mapping[str, Any]) -> int | None:
    y = str(album.get("release_date") or "")[:4]
    return int(y) if y.isdigit() and 1900 <= int(y) <= 2100 else None


# --- SQL ----------------------------------------------------------------------------------------------------


def on_list_sql(album: str, e: Entry) -> list[str]:
    """Put the album (an SQL expression for its id) on the list, and take the article's link if it has none."""
    out = [
        "INSERT INTO album_lists (album_id, list_id, external_id, year, winner) "
        f"VALUES ({album}, {LIST_ID}, {q(e.key)}, {q(e.year)}, {q(e.winner)}) ON CONFLICT DO NOTHING;"
    ]
    if e.wikipedia_url:
        url = q(e.wikipedia_url)
        out.append(f"UPDATE albums SET wikipedia_url = {url} WHERE id = {album} AND wikipedia_url IS NULL;")
    return out


def new_album_sql(e: Entry, spotify: Mapping[str, Any] | None) -> tuple[str, list[str]]:
    """Add an album for the entry: (an SQL expression for its id, the statements)."""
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


# --- Run ----------------------------------------------------------------------------------------------------


def plan(
    entries: list[Entry],
    albums: list[Mapping[str, Any]],
    on_list: Mapping[str, int],
    find: Callable[[Entry], Mapping[str, Any] | None],
    save: Callable[[list[str]], None],
) -> Stats:
    """Work out and save the statements for every entry not yet on the list. on_list maps the entries already
    there (external_id) to their album ids; albums is every album in D1 (id, spotifyId, title, artist).
    Saves every SAVE_EVERY entries, and on the way out, whatever stops the run."""
    by_spotify = {a["spotifyId"]: a["id"] for a in albums if a.get("spotifyId")}
    by_name: dict[tuple[str, str], int] = {}
    by_title: dict[str, list[Mapping[str, Any]]] = {}
    for a in albums:
        by_name.setdefault(name_key(a["artist"], a["title"]), a["id"])
        by_title.setdefault(norm(a["title"]), []).append(a)

    def in_d1(e: Entry) -> int | None:
        """An album already in D1 with the entry's title and artist: the same artist first, else one written
        differently that same_artist() allows."""
        exact = by_name.get(name_key(e.artist, e.title))
        if exact is not None:
            return exact
        return next((a["id"] for a in by_title.get(norm(e.title), []) if same_artist([a["artist"]], e.artist)), None)

    taken = set(on_list.values())  # albums already on the list: never put on it twice
    counts = Stats()
    pending: list[str] = []
    try:
        for i, e in enumerate(x for x in entries if x.key not in on_list):
            album_id = in_d1(e)
            how = "already in D1"
            if album_id is None:
                spotify = find(e)
                album_id = by_spotify.get(spotify["id"]) if spotify else None
                if album_id is not None:
                    how = "already in D1 (Spotify id)"
                else:
                    how = "new from Spotify" if spotify else "new, not on Spotify"
            if album_id is not None:
                if album_id in taken:
                    counts["skipped: matched an album already on the list"] += 1
                    print(f"  skipped {e.year} {e.artist} - {e.title}: already on the list", flush=True)
                    continue
                taken.add(album_id)
                pending += on_list_sql(q(album_id), e)
            else:
                expr, sql = new_album_sql(e, spotify)
                if spotify:
                    by_spotify[spotify["id"]] = -1 - i  # a placeholder: the real id comes from D1
                    taken.add(by_spotify[spotify["id"]])
                else:
                    print(f"  not on Spotify: {e.year} {e.artist} - {e.title}", flush=True)
                pending += sql + on_list_sql(expr, e)
            counts[how] += 1
            if (i + 1) % SAVE_EVERY == 0:
                save(pending)
                pending = []
    except Stop as err:
        print(f"Stopped early: {err}", flush=True)
    finally:
        save(pending)
    return counts


def reset_sql() -> list[str]:
    """Take every entry off the list, and delete the albums only it held, unless rated or rating-imported.
    (Deleting an album takes its list entry with it.)"""
    return [
        f"DELETE FROM albums WHERE id IN (SELECT album_id FROM album_lists WHERE list_id = {LIST_ID})"
        f" AND NOT EXISTS (SELECT 1 FROM album_lists o WHERE o.album_id = albums.id AND o.list_id <> {LIST_ID})"
        " AND NOT EXISTS (SELECT 1 FROM ratings r WHERE r.album_id = albums.id)"
        " AND NOT EXISTS (SELECT 1 FROM rating_imports i WHERE i.album_id = albums.id);",
        f"DELETE FROM album_lists WHERE list_id = {LIST_ID};",
    ]


def main() -> None:
    cid, secret = os.environ.get("SPOTIFY_CLIENT_ID"), os.environ.get("SPOTIFY_CLIENT_SECRET")
    if not (cid and secret):
        print("SPOTIFY_CLIENT_ID or SPOTIFY_CLIENT_SECRET not set; skipping the Mercury Prize")
        return
    stats = Stats()
    entries = shortlists(download_article(stats))
    years = {e.year for e in entries}
    if len(entries) < MIN_ENTRIES:
        raise RuntimeError(f"only {len(entries)} albums read from the article; has its table changed?")
    print(f"{len(entries)} shortlisted albums, {min(years)} to {max(years)}", flush=True)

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
    # Winners are kept up to date for entries already stored (cheap, and the article can be corrected).
    d1_write(
        [
            f"UPDATE album_lists SET winner = {q(e.winner)} WHERE list_id = {LIST_ID} AND external_id = {q(e.key)} "
            f"AND winner <> {q(e.winner)};"
            for e in entries
            if e.key in on_list
        ]
    )
    client = Client(cid, secret, stats, deadline=time.monotonic() + BUDGET)
    counts = plan(entries, albums, on_list, lambda e: search(client.get, e), d1_write)
    print(f"New on the list: {counts.summary()}", flush=True)
    print(f"Responses: {stats.summary()}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # the workflow step is continue-on-error, so failing here flags it without blocking the sync
        print(f"::warning::Mercury Prize sync stopped early: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
