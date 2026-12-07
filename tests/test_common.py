"""_common.py: JSON files, Retry-After, lookups to remember, Spotify id changes, and fetch() retries."""

from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import urllib.request
from typing import Any

import pytest

import _common
from _common import (
    NotFound,
    OutOfTime,
    Stats,
    WaitTooLong,
    atomic_write_json,
    fetch,
    follow_renames,
    load_json,
    parse_retry_after,
    recently_checked,
    renamed_spotify_ids,
)
from fakes import Clock, Opener, http_error, ok

NOW = dt.datetime(2026, 12, 7, 12, 0, 0, tzinfo=dt.UTC)


# --- JSON files ---------------------------------------------------------------------------------------------


def test_atomic_write_json_writes_sorted_utf8(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "x.json"
    atomic_write_json(path, {"b": {"z": 1, "a": "Björk"}, "a": 2})
    assert path.read_text(encoding="utf-8") == '{\n "a": 2,\n "b": {\n  "a": "Björk",\n  "z": 1\n }\n}\n'
    assert load_json(path) == {"a": 2, "b": {"z": 1, "a": "Björk"}}
    assert [p.name for p in tmp_path.iterdir()] == ["x.json"]


def test_atomic_write_json_keeps_the_old_file_if_writing_fails(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "x.json"
    path.write_text('{"old": true}\n')

    def fail(*_: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError, match="disk full"):
        atomic_write_json(path, {"new": True})
    assert path.read_text() == '{"old": true}\n'
    assert [p.name for p in tmp_path.iterdir()] == ["x.json"]  # no temp file left behind


def test_load_json_default_when_missing(tmp_path: pathlib.Path) -> None:
    assert load_json(tmp_path / "nope.json", {}) == {}
    assert load_json(tmp_path / "nope.json") is None


# --- Retry-After ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "seconds"),
    [
        ("120", 120.0),
        ("0", 0.0),
        (" 7 ", 7.0),
        ("Mon, 07 Dec 2026 12:01:30 GMT", 90.0),
        ("Mon, 07 Dec 2026 12:01:30 -0000", 90.0),
        ("Tue, 08 Dec 2026 12:00:00 GMT", 86400.0),
        ("Mon, 07 Dec 2026 11:00:00 GMT", 0.0),  # already past
        ("", None),
        (None, None),
        ("soon", None),
        ("-5", None),
        ("1.5", None),
    ],
)
def test_parse_retry_after(header: str | None, seconds: float | None) -> None:
    assert parse_retry_after(header, now=NOW) == seconds


# --- Lookups that found nothing ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        ({"checked": "2026-12-01"}, True),
        ({"checked": "2026-10-13"}, True),  # 8 weeks less a day
        ({"checked": "2026-10-12"}, False),  # 8 weeks ago: due again
        ({"checked": "not a date"}, False),
        ({"checked": None}, False),
        ({"wikipedia": "https://en.wikipedia.org/wiki/X"}, False),
        ({}, False),
        (None, False),
        (1234, False),
    ],
)
def test_recently_checked(entry: object, expected: bool) -> None:
    assert recently_checked(entry, dt.date(2026, 12, 7)) is expected


# --- Spotify id changes -----------------------------------------------------------------------------------------


def test_renamed_spotify_ids_and_follow_renames() -> None:
    old = [{"id": "A", "spotifyId": "A"}, {"id": "B", "spotifyId": "B"}, {"id": "C", "spotifyId": "C"}]
    new = [
        {"id": "A", "spotifyId": "A2"},
        {"id": "B", "spotifyId": "B"},
        {"id": "D", "spotifyId": "D"},
        {"id": "C", "spotifyId": "C2"},
    ]
    renames = renamed_spotify_ids(old, new)
    assert renames == {"A": "A2", "C": "C2"}
    entries = {"A": 1, "B": 2, "C": 3, "C2": 4}
    assert follow_renames(entries, renames) == 1
    assert entries == {"A2": 1, "B": 2, "C": 3, "C2": 4}  # C2 already had an entry: C's stays where it was


def test_committed_albums_outside_the_repo_is_empty(tmp_path: pathlib.Path) -> None:
    assert _common.committed_albums(tmp_path / "albums-stats.json") == []


# --- fetch() -------------------------------------------------------------------------------------------------------


def get(opener: Opener, clock: Clock, **kwargs: Any) -> Any:
    options: dict[str, Any] = {
        "stats": Stats(),
        "label": "test",
        "parse": lambda b: b.decode(),
        "attempts": 3,
        "backoff": lambda attempt: 10.0 * (attempt + 1),
        "max_wait": 300.0,
        "opener": opener,
        **clock.options(),
    }
    options.update(kwargs)
    return fetch(lambda: urllib.request.Request("https://example.test/x"), **options)


def test_fetch_returns_the_parsed_body_and_counts_it() -> None:
    stats, clock = Stats(), Clock()
    assert get(Opener([ok("hello")]), clock, stats=stats) == "hello"
    assert stats == {"test 200": 1}
    assert clock.sleeps == []


def test_fetch_honours_retry_after_then_succeeds() -> None:
    clock = Clock()
    assert get(Opener([http_error(429, "42"), http_error(503), ok("x")]), clock) == "x"
    assert clock.sleeps == [42.0, 20.0]  # Retry-After, then backoff(1)


def test_fetch_does_not_sleep_after_the_last_attempt() -> None:
    clock, stats = Clock(), Stats()
    assert get(Opener([http_error(500)] * 3), clock, stats=stats) is None
    assert clock.sleeps == [10.0, 20.0]
    assert stats == {"test 500": 3}


def test_fetch_retries_network_errors_and_bad_bodies() -> None:
    clock = Clock()
    opener = Opener([ConnectionResetError("reset"), ok(b"not json"), ok(b"[1]")])
    assert get(opener, clock, parse=json.loads) == [1]
    assert len(clock.sleeps) == 2


@pytest.mark.parametrize("code", [400, 404, 410])
def test_fetch_raises_not_found(code: int) -> None:
    with pytest.raises(NotFound):
        get(Opener([http_error(code)]), Clock())


def test_fetch_gives_up_quietly_on_other_client_errors() -> None:
    clock = Clock()
    assert get(Opener([http_error(405)]), clock) is None
    assert clock.sleeps == []


def test_fetch_refuses_a_long_wait() -> None:
    clock = Clock()
    with pytest.raises(WaitTooLong):
        get(Opener([http_error(429, "86400")]), clock)
    assert clock.sleeps == []


def test_fetch_wont_sleep_past_the_deadline() -> None:
    clock = Clock()
    with pytest.raises(OutOfTime):
        get(Opener([http_error(429, "60")]), clock, deadline=clock.now + 30)
    assert clock.sleeps == []


def test_fetch_checks_the_deadline_before_each_attempt() -> None:
    clock = Clock()
    with pytest.raises(OutOfTime):
        get(Opener([]), clock, deadline=clock.now)


def test_fetch_handler_can_ask_for_an_immediate_retry() -> None:
    clock, seen = Clock(), []

    def handler(e: Any) -> str | None:
        seen.append(e.code)
        return _common.RETRY if e.code == 401 else None

    assert get(Opener([http_error(401), ok("y")]), clock, on_http_error=handler) == "y"
    assert seen == [401] and clock.sleeps == []
