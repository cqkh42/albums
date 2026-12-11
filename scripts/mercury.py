"""The Mercury Prize list: its file, and the names, Wikipedia and Spotify code its scripts share.

data/mercury.json holds every shortlisted album since 1992, one per line, in the article's order:

    {"year": 2024, "winner": true, "artist": "English Teacher", "title": "This Could Be Texas",
     "spotify": "6l2X...", "wikipedia": "https://en.wikipedia.org/wiki/This_Could_Be_Texas"}

spotify is the album's Spotify id, or null where Spotify has none (the page then shows the title for a cover).
The file is the list: sync_mercury.py makes D1 match it every week, draft_mercury.py adds a new year's
shortlist from Wikipedia with Spotify's best guesses, and watch_mercury.py opens an issue when the Mercury
Prize website lists albums the file lacks. A wrong or missing Spotify id is put right by editing the file.
"""

from __future__ import annotations

import dataclasses
import html.parser
import json
import pathlib
import re
import unicodedata
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from _common import ROOT, USER_AGENT, WIKI_URL, NotFound, Stats, fetch
from fetch_durations import API, Stop

LIST = "mercury"
ARTICLE = "https://en.wikipedia.org/w/api.php?action=parse&page=Mercury_Prize&prop=text&format=json&formatversion=2"
WIKI = "https://en.wikipedia.org"
FIRST_YEAR = 1992
# About 12 albums a year since 1992; far fewer means the table changed shape and the parse went wrong.
MIN_ENTRIES = 300
DATA = ROOT / "data" / "mercury.json"
DASH = re.compile("\\s+[\u2013\u2014]\\s+")  # "Artist - Album": an en dash, now and then an em dash


@dataclasses.dataclass(frozen=True)
class Entry:
    year: int
    artist: str
    title: str
    winner: bool
    wikipedia_url: str | None = None
    spotify: str | None = None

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
    r"|\s-\s.*(?:remaster|edition|deluxe|expanded|version|anniversary).*"
    r"|\s+\d+(?:st|nd|rd|th)\s+anniversary(?:\s+edition)?)$",
    re.IGNORECASE,
)


def norm(s: str, *, artist: bool = False) -> str:
    """An artist or title for comparing: case, accents, punctuation, "&", a leading "The" (artists) and an
    edition note (titles) set aside."""
    if not artist:
        s = EDITION.sub("", s)
    raw = s.strip().casefold()
    s = slug(s)
    if artist:
        s = re.sub(r"^the-", "", s)
    else:
        # "Part 1", "Pt. I" and "Part I" alike.
        s = re.sub(r"\bpart\b", "pt", s)
        s = re.sub(r"\bpt-(iv|i{1,3})\b", lambda m: f"pt-{ROMAN[m.group(1)]}", s)
    # A name of symbols alone ("÷") has no slug: compare it as written.
    return s.replace("-", "") or raw


ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4}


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


# A composer before a classical title: "Bryars: Jesus' Blood Never Failed Me Yet", "Tavener - Svyati".
COMPOSER = re.compile(r"^(.{3,}?)\s*(?::|\s-)\s+(.+)$")


def titles(name: str, artists: list[str], artist: str) -> list[str]:
    """A Spotify title, and the same without a composer's name before it when the name is one of the album's
    artists or the entry's ("Adès: Asyla" by Thomas Adès)."""
    out = [name]
    m = COMPOSER.match(name)
    if m:
        who = norm(m.group(1), artist=True)
        if who and any(who in norm(n, artist=True) for n in [*artists, artist]):
            out.append(m.group(2))
    return out


def pick(results: Iterable[Any], e: Entry) -> Mapping[str, Any] | None:
    """Spotify's best album for the entry: the first with the same title and one of the same artists."""
    for a in results:
        if not isinstance(a, Mapping) or not isinstance(a.get("id"), str) or not isinstance(a.get("name"), str):
            continue
        artists = [x.get("name") or "" for x in a.get("artists") or [] if isinstance(x, Mapping)]
        if same_artist(artists, e.artist) and any(same(t, e.title) for t in titles(a["name"], artists, e.artist)):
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
    # Spotify's album search misses some albums outright (Paul Weller's Wake Up the Nation): look through the
    # artist's own albums instead.
    found = artist_albums(get, e, seen)
    if found:
        return found
    log(f"  no Spotify match for {e.year} {e.artist} - {e.title}. Spotify offered:\n" + "\n".join(seen))
    return None


def artist_albums(
    get: Callable[[str], Mapping[str, Any] | None], e: Entry, seen: list[str]
) -> Mapping[str, Any] | None:
    """The entry's album among its artist's albums on Spotify (two calls), or None."""
    url = f"{API}/search?" + urllib.parse.urlencode({"q": e.artist, "type": "artist", "limit": 5})
    try:
        body = get(url)
    except NotFound:
        return None
    if body is None:
        raise Stop("Spotify search failed")
    artists = [
        a
        for a in (body.get("artists") or {}).get("items") or []
        if isinstance(a, Mapping) and isinstance(a.get("id"), str)
    ]
    # The artist of exactly that name first, else one same_artist() allows ("Roni Size" for "Roni Size & Reprazent").
    exact = [a for a in artists if same(a.get("name") or "", e.artist, artist=True)]
    artist = next(iter(exact), None) or next((a for a in artists if same_artist([a.get("name") or ""], e.artist)), None)
    if not artist:
        seen.append(f"    artist {e.artist}: not found")
        return None
    query = urllib.parse.urlencode({"include_groups": "album,single,compilation", "limit": 50})
    try:
        body = get(f"{API}/artists/{urllib.parse.quote(artist['id'])}/albums?{query}")
    except NotFound:
        return None
    if body is None:
        raise Stop("Spotify search failed")
    items = [{**a, "artists": a.get("artists") or [artist]} for a in body.get("items") or [] if isinstance(a, Mapping)]
    found = pick(items, e)
    if not found:
        names = "; ".join(describe(a) for a in items[:12]) or "nothing"
        seen.append(f"    {artist.get('name')}'s albums: {names}")
    return found


def covers(album: Mapping[str, Any]) -> list[dict[str, Any]]:
    imgs = [i for i in album.get("images") or [] if isinstance(i, Mapping) and isinstance(i.get("url"), str)]
    out = [{"url": i["url"], "width": i.get("width"), "height": i.get("height")} for i in imgs]
    return sorted(out, key=lambda i: -(i["width"] or 0))


def release_year(album: Mapping[str, Any]) -> int | None:
    y = str(album.get("release_date") or "")[:4]
    return int(y) if y.isdigit() and 1900 <= int(y) <= 2100 else None


# --- The file -----------------------------------------------------------------------------------------------

FIELDS = ("year", "winner", "artist", "title", "spotify", "wikipedia")


def load(path: pathlib.Path = DATA) -> list[Entry]:
    """The list's entries, checked: a year, a winner flag, an artist and title, and a unique key each."""
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise ValueError(f"{path.name}: not a list")
    out: list[Entry] = []
    keys: set[str] = set()
    for i, r in enumerate(rows, 1):
        if not isinstance(r, dict) or set(r) - set(FIELDS):
            raise ValueError(f"{path.name} entry {i}: expected only the fields {', '.join(FIELDS)}")
        e = Entry(r.get("year"), r.get("artist"), r.get("title"), r.get("winner"), r.get("wikipedia"), r.get("spotify"))
        ok = (
            isinstance(e.year, int)
            and FIRST_YEAR <= e.year <= 2100
            and isinstance(e.winner, bool)
            and all(isinstance(v, str) and v.strip() for v in (e.artist, e.title))
            and (e.spotify is None or (isinstance(e.spotify, str) and re.fullmatch(r"[A-Za-z0-9]{22}", e.spotify)))
            and (e.wikipedia_url is None or (isinstance(e.wikipedia_url, str) and WIKI_URL.fullmatch(e.wikipedia_url)))
        )
        if not ok:
            raise ValueError(
                f"{path.name} entry {i} ({r.get('year')} {r.get('artist')} - {r.get('title')}) is malformed"
            )
        if e.key in keys:
            raise ValueError(f"{path.name} entry {i}: {e.key} is listed twice")
        keys.add(e.key)
        out.append(e)
    return out


def dump(entries: list[Entry], path: pathlib.Path = DATA) -> None:
    """Write the entries one to a line, so a change shows as a change to that album's line."""
    rows = [
        {
            "year": e.year,
            "winner": e.winner,
            "artist": e.artist,
            "title": e.title,
            "spotify": e.spotify,
            "wikipedia": e.wikipedia_url,
        }
        for e in entries
    ]
    text = "[\n" + ",\n".join("  " + json.dumps(r, ensure_ascii=False) for r in rows) + "\n]\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
