"""draft_mercury.py: adding the article's new albums and winners to the file."""

from __future__ import annotations

from draft_mercury import merge
from mercury import Entry


def test_adds_new_albums_after_their_year_and_takes_winners() -> None:
    have = [
        Entry(2024, "English Teacher", "This Could Be Texas", False, None, "1aaaaaaaaaaaaaaaaaaaaa"),
        Entry(2024, "Beth Gibbons", "Lives Outgrown", False),
        Entry(2025, "Sam Fender", "People Watching", True),
    ]
    article = [
        Entry(
            2024, "English Teacher", "This Could Be Texas", True, "https://en.wikipedia.org/wiki/This_Could_Be_Texas"
        ),
        Entry(2024, "Beth Gibbons", "Lives Outgrown", False),
        Entry(2024, "Charli XCX", "Brat", False, "https://en.wikipedia.org/wiki/Brat_(album)"),
        Entry(2025, "Sam Fender", "People Watching", True),
        Entry(2026, "RAYE", "This Music May Contain Hope", False),
    ]
    entries, new, changed = merge(have, article)
    assert [(e.year, e.artist) for e in entries] == [
        (2024, "English Teacher"),
        (2024, "Beth Gibbons"),
        (2024, "Charli XCX"),
        (2025, "Sam Fender"),
        (2026, "RAYE"),
    ]
    assert [e.artist for e in new] == ["Charli XCX", "RAYE"]
    assert all(e.spotify is None for e in new)
    assert new[0].wikipedia_url == "https://en.wikipedia.org/wiki/Brat_(album)"
    # The winner flag comes from the article; the Spotify id and everything else stay as the file has them.
    assert changed == [entries[0]] and entries[0].winner is True and entries[0].spotify == "1aaaaaaaaaaaaaaaaaaaaa"
    assert entries[0].wikipedia_url is None


def test_never_removes_an_album_the_article_lacks() -> None:
    have = [Entry(1992, "Primal Scream", "Screamadelica", True)]
    entries, new, changed = merge(have, [])
    assert entries == have and new == [] and changed == []
