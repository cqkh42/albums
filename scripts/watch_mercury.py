"""Check the Mercury Prize website's shortlist against data/mercury.json.

    python3 scripts/watch_mercury.py [--body FILE]

Reads https://www.mercuryprize.com/shortlist/ (the year in its heading, then each album as a title with its
artist under it) and lists the albums the file doesn't have for that year, matched by title and artist as the
sync matches them ("War Child" for "Artists for War Child"). With --body it writes an issue body for them to
FILE, and prints how many there are; the watch workflow opens or updates an issue when there are any.
"""

from __future__ import annotations

import html
import re
import sys
import urllib.request

from _common import USER_AGENT, Stats, fetch
from mercury import Entry, load, same, same_artist

SHORTLIST = "https://www.mercuryprize.com/shortlist/"
# The album cards: a title in an <h2>, then the artist in the purple line under it.
CARD = re.compile(r"<h2[^>]*>\s*(.*?)\s*</h2>\s*<p[^>]*\bmercury-purple\b[^>]*>\s*(.*?)\s*</p>", re.S)
YEAR = re.compile(r"<h1[^>]*>\s*(\d{4})\s+Mercury Prize", re.S | re.I)
# Fewer albums than this means the page changed shape, not that the shortlist shrank.
MIN_CARDS = 6


def text(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", s))).strip()


def read_shortlist(page: str) -> tuple[int, list[tuple[str, str]]]:
    """(the year, [(artist, title)]) from the shortlist page. Raises ValueError if the page isn't as expected."""
    year = YEAR.search(page)
    cards = [(text(artist), text(title)) for title, artist in CARD.findall(page)]
    cards = [c for c in cards if c[0] and c[1]]
    if not year or len(cards) < MIN_CARDS:
        raise ValueError(f"the shortlist page has changed shape (year: {bool(year)}, albums: {len(cards)})")
    return int(year.group(1)), cards


def missing(year: int, cards: list[tuple[str, str]], entries: list[Entry]) -> list[tuple[str, str]]:
    """The shortlist's albums with no entry of that year in the file."""
    that_year = [e for e in entries if e.year == year]
    return [
        (artist, title)
        for artist, title in cards
        if not any(
            same(e.title, title) and (same_artist([artist], e.artist) or same_artist([e.artist], artist))
            for e in that_year
        )
    ]


def issue_body(year: int, new: list[tuple[str, str]]) -> str:
    rows = "\n".join(f"- {artist}: *{title}*" for artist, title in new)
    return (
        f"The Mercury Prize website's [{year} shortlist]({SHORTLIST}) has {len(new)} album"
        f"{'' if len(new) == 1 else 's'} that `data/mercury.json` doesn't:\n\n{rows}\n\n"
        "To add them, run `python3 scripts/draft_mercury.py` once Wikipedia's Mercury Prize article lists them "
        "(or the **Draft Mercury Prize entries** workflow), check the Spotify ids it picks, and commit the file. "
        "The weekly sync then puts them on the site.\n\n"
        "_Opened by the Watch the Mercury Prize workflow, which updates this issue while albums are missing._\n"
    )


def main() -> None:
    page = fetch(
        lambda: urllib.request.Request(SHORTLIST, headers={"User-Agent": USER_AGENT, "Accept": "text/html"}),
        stats=Stats(),
        label="mercuryprize",
        parse=lambda b: b.decode("utf-8", "replace"),
        attempts=3,
        backoff=lambda attempt: 10.0 * (attempt + 1),
        max_wait=120,
    )
    if page is None:
        raise RuntimeError("couldn't download the Mercury Prize shortlist page")
    year, cards = read_shortlist(page)
    new = missing(year, cards, load())
    print(f"{year} shortlist: {len(cards)} albums, {len(new)} not in data/mercury.json", file=sys.stderr)
    for artist, title in new:
        print(f"  {artist} - {title}", file=sys.stderr)
    if "--body" in sys.argv[1:]:
        path = sys.argv[sys.argv.index("--body") + 1]
        with open(path, "w", encoding="utf-8") as f:
            f.write(issue_body(year, new) if new else "")
    print(len(new))


if __name__ == "__main__":
    main()
