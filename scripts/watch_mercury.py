"""Check Wikipedia's Mercury Prize shortlists against data/mercury.json.

    python3 scripts/watch_mercury.py [--body FILE]

Reads the shortlists table in Wikipedia's Mercury Prize article, as draft_mercury.py does, and lists what a
draft would change: albums the file lacks, and winners it doesn't have yet. With --body it writes an issue body
for them to FILE, and prints how many there are; the watch workflow opens or updates an issue when there are any.
"""

from __future__ import annotations

import sys

from _common import Stats
from draft_mercury import merge
from mercury import MIN_ENTRIES, Entry, download_article, load, shortlists

ARTICLE_URL = "https://en.wikipedia.org/wiki/Mercury_Prize"


def issue_body(new: list[Entry], winners: list[Entry]) -> str:
    parts = [f"Wikipedia's [Mercury Prize article]({ARTICLE_URL}) has changes `data/mercury.json` doesn't:\n"]
    if new:
        rows = "\n".join(f"- {e.year}: {e.artist}, *{e.title}*{' (winner)' if e.winner else ''}" for e in new)
        parts.append(f"**New albums ({len(new)})**\n\n{rows}\n")
    if winners:
        rows = "\n".join(
            f"- {e.year}: {e.artist}, *{e.title}* {'won' if e.winner else 'is no longer the winner'}" for e in winners
        )
        parts.append(f"**Winners ({len(winners)})**\n\n{rows}\n")
    parts.append(
        "To take them, run the **Draft Mercury Prize entries** workflow (or `python3 scripts/draft_mercury.py`), "
        "check the Spotify ids it picks in the pull request it opens, and merge it. The site picks them up then.\n\n"
        "_Opened by the Watch the Mercury Prize workflow, which updates this issue while there are changes to take._\n"
    )
    return "\n".join(parts)


def main() -> None:
    article = shortlists(download_article(Stats()))
    if len(article) < MIN_ENTRIES:
        raise RuntimeError(f"only {len(article)} albums read from the article; has its table changed?")
    _, new, winners = merge(load(), article)
    print(f"{len(article)} albums in the article: {len(new)} new, {len(winners)} winner changes", file=sys.stderr)
    for e in [*new, *winners]:
        print(f"  {e.year} {e.artist} - {e.title}{' (winner)' if e.winner else ''}", file=sys.stderr)
    if "--body" in sys.argv[1:]:
        path = sys.argv[sys.argv.index("--body") + 1]
        with open(path, "w", encoding="utf-8") as f:
            f.write(issue_body(new, winners) if new or winners else "")
    print(len(new) + len(winners))


if __name__ == "__main__":
    main()
