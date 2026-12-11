"""watch_mercury.py: the issue body for what Wikipedia has that data/mercury.json doesn't."""

from __future__ import annotations

from mercury import Entry
from watch_mercury import issue_body


def test_issue_body_lists_new_albums_and_winners() -> None:
    body = issue_body(
        [Entry(2027, "JADE", "That's Showbiz Baby!", False), Entry(2027, "RAYE", "Hope", True)],
        [Entry(2026, "RAYE", "This Music May Contain Hope", True)],
    )
    assert "**New albums (2)**" in body
    assert "- 2027: JADE, *That's Showbiz Baby!*\n" in body
    assert "- 2027: RAYE, *Hope* (winner)" in body
    assert "**Winners (1)**" in body and "- 2026: RAYE, *This Music May Contain Hope* won" in body
    assert "Draft Mercury Prize entries" in body


def test_issue_body_leaves_out_an_empty_section() -> None:
    body = issue_body([Entry(2027, "JADE", "That's Showbiz Baby!", False)], [])
    assert "New albums" in body and "Winners" not in body
