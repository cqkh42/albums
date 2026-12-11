"""watch_mercury.py: reading the Mercury Prize website's shortlist and finding albums the file lacks."""

from __future__ import annotations

import pytest

from mercury import Entry
from watch_mercury import issue_body, missing, read_shortlist


def card(title: str, artist: str) -> str:
    return (
        '<div class="p-8 flex flex-col justify-center">'
        f'<h2 class="text-2xl font-display font-bold text-foreground mb-1">\n  {title}\n</h2>\n'
        f'<p class="text-lg font-display font-medium text-mercury-purple mb-4">\n  {artist}\n</p>'
        '<p class="font-body text-muted-foreground">About the album.</p></div>'
    )


ALBUMS = [
    ("This Music May Contain Hope", "RAYE"),
    ("Antidepressants", "Suede"),
    ("HELP(2)", "War Child"),
    ("Everybody Scream", "Florence &#x2B; the Machine"),
    ("That&#x27;s Showbiz Baby!", "JADE"),
    ("The Art of Loving", "Olivia Dean"),
]
PAGE = '<h1 class="sr-only">2026 Mercury Prize</h1>' + "".join(card(t, a) for t, a in ALBUMS)


def test_reads_the_year_and_albums() -> None:
    year, cards = read_shortlist(PAGE)
    assert year == 2026
    assert cards[0] == ("RAYE", "This Music May Contain Hope")
    assert ("Florence + the Machine", "Everybody Scream") in cards
    assert ("JADE", "That's Showbiz Baby!") in cards


def test_refuses_a_page_that_changed_shape() -> None:
    with pytest.raises(ValueError, match="changed shape"):
        read_shortlist("<h1>2026 Mercury Prize</h1>" + card("One", "A"))
    with pytest.raises(ValueError, match="changed shape"):
        read_shortlist("".join(card(t, a) for t, a in ALBUMS))


def test_lists_only_the_albums_the_file_lacks_for_that_year() -> None:
    _, cards = read_shortlist(PAGE)
    entries = [
        Entry(2026, "Raye", "This Music May Contain Hope", True),
        Entry(2026, "Suede", "Antidepressants", False),
        Entry(2026, "Artists for War Child", "Help(2)", False),
        Entry(2026, "Florence and the Machine", "Everybody Scream", False),
        Entry(2025, "Olivia Dean", "The Art of Loving", False),  # another year doesn't count
    ]
    assert missing(2026, cards, entries) == [("JADE", "That's Showbiz Baby!"), ("Olivia Dean", "The Art of Loving")]


def test_issue_body_lists_them() -> None:
    body = issue_body(2026, [("JADE", "That's Showbiz Baby!")])
    assert "1 album that `data/mercury.json` doesn't" in body
    assert "- JADE: *That's Showbiz Baby!*" in body
