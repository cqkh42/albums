"""draft_mercury.py: adding the article's new albums and winners to the file."""

from __future__ import annotations

from draft_mercury import article_title, from_wikidata, merge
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


def test_takes_spotify_ids_from_wikidata_in_batches() -> None:
    entries = [
        Entry(
            1998,
            "Propellerheads",
            "Decksandrumsandrockandroll",
            False,
            "https://en.wikipedia.org/wiki/Decksandrumsandrockandroll",
        ),
        Entry(1998, "Eliza Carthy", "Red Rice", False, "https://en.wikipedia.org/wiki/Red_Rice_(album)"),
        Entry(1993, "Stan Tracey", "Portraits Plus", False),  # no article: not asked about
    ]
    asked: list[str] = []

    def get(url: str):
        asked.append(url)
        return {
            "entities": {
                "Q1": {
                    "sitelinks": {"enwiki": {"title": "Decksandrumsandrockandroll"}},
                    "claims": {"P2205": [{"mainsnak": {"datavalue": {"value": "4AbPovKDCGEQ7JBlkh6LTo"}}}]},
                },
                "Q2": {"sitelinks": {"enwiki": {"title": "Red Rice (album)"}}, "claims": {}},
                "Q3": {
                    "sitelinks": {"enwiki": {"title": "Bad"}},
                    "claims": {"P2205": [{"mainsnak": {"datavalue": {"value": "nope"}}}]},
                },
            }
        }

    assert from_wikidata(entries, get) == {"1998-propellerheads-decksandrumsandrockandroll": "4AbPovKDCGEQ7JBlkh6LTo"}
    assert len(asked) == 1 and "Red+Rice+%28album%29" in asked[0] and "Portraits" not in asked[0]


def test_article_title_reads_english_links_only() -> None:
    assert (
        article_title("https://en.wikipedia.org/wiki/Jesus%27_Blood_Never_Failed_Me_Yet")
        == "Jesus' Blood Never Failed Me Yet"
    )
    assert article_title("https://de.wikipedia.org/wiki/Asyla") is None
