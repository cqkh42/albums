"""fetch_durations.py: summing track pages, Spotify's errors and limits, and never losing progress."""

from __future__ import annotations

from typing import Any

import pytest

import fetch_durations
from _common import NotFound, Stats
from fakes import Clock, Opener, http_error, ok
from fetch_durations import Client, Stop, album_duration, collect

TOKEN = {"access_token": "t1", "expires_in": 3600}


def tracks(*ms: int, next_url: str | None = None) -> dict[str, Any]:
    return {"items": [{"duration_ms": m} for m in ms], "next": next_url}


# --- Summing tracks ----------------------------------------------------------------------------------------------


def test_album_duration_follows_pages() -> None:
    pages = {"p2": tracks(30, next_url="p3"), "p3": tracks(400)}
    assert album_duration({"tracks": tracks(1, 2, next_url="p2")}, pages.get) == 433


def test_album_duration_partial_page_is_none() -> None:
    pages = {"p2": tracks(30, next_url="p3")}
    assert album_duration({"tracks": tracks(1, next_url="p2")}, pages.get) is None


def test_album_duration_vanished_page_is_none_not_not_found() -> None:
    def get(_url: str) -> None:
        raise NotFound(404)

    assert album_duration({"tracks": tracks(1, next_url="p2")}, get) is None


def test_album_without_track_lengths_is_not_found() -> None:
    with pytest.raises(NotFound):
        album_duration({"tracks": {"items": [{"name": "x"}, "junk"], "next": None}}, {}.get)


# --- The client --------------------------------------------------------------------------------------------------


def client(script: list[Any], clock: Clock | None = None, deadline: float | None = None) -> tuple[Client, Opener]:
    opener = Opener(script)
    clock = clock or Clock()
    return Client("id", "secret", Stats(), deadline, opener=opener, **clock.options()), opener


def test_duration_sums_every_page() -> None:
    c, opener = client([ok(TOKEN), ok({"tracks": tracks(100, 200, next_url="https://api/p2")}), ok(tracks(300))])
    assert c.duration("abc") == 600
    assert [r.full_url for r in opener.requests[1:]] == [f"{fetch_durations.API}/albums/abc", "https://api/p2"]
    assert opener.requests[1].get_header("Authorization") == "Bearer t1"


def test_duration_partial_pages_is_none() -> None:
    c, _ = client([ok(TOKEN), ok({"tracks": tracks(100, next_url="https://api/p2")})] + [http_error(500)] * 4)
    assert c.duration("abc") is None


def test_huge_retry_after_stops_the_run() -> None:
    clock = Clock()
    c, _ = client([ok(TOKEN), http_error(429, "86400")], clock)
    with pytest.raises(Stop, match="86400"):
        c.duration("abc")
    assert clock.sleeps == []


def test_short_retry_after_is_waited_out() -> None:
    clock = Clock()
    c, _ = client([ok(TOKEN), http_error(429, "3"), ok({"tracks": tracks(5)})], clock)
    assert c.duration("abc") == 5
    assert clock.sleeps == [3.0]


def test_expired_token_is_renewed() -> None:
    c, opener = client([ok(TOKEN), http_error(401), ok({"access_token": "t2"}), ok({"tracks": tracks(7)})])
    assert c.duration("abc") == 7
    assert opener.requests[-1].get_header("Authorization") == "Bearer t2"


@pytest.mark.parametrize("code", [400, 404])
def test_unknown_album_is_not_found(code: int) -> None:
    c, _ = client([ok(TOKEN), http_error(code)])
    with pytest.raises(NotFound):
        c.duration("abc")


def test_forbidden_stops_the_run() -> None:
    c, _ = client([ok(TOKEN), http_error(403)])
    with pytest.raises(Stop, match="403"):
        c.duration("abc")


@pytest.mark.parametrize("response", [http_error(400), http_error(401), ok({"error": "nope"})])
def test_bad_credentials_stop_the_run(response: Any) -> None:
    c, _ = client([response])
    with pytest.raises(Stop, match="token"):
        c.duration("abc")


def test_budget_spent_stops_the_run() -> None:
    clock = Clock()
    c, _ = client([ok(TOKEN), http_error(503, "60")], clock, deadline=clock.now + 30)
    with pytest.raises(Stop, match="time"):
        c.duration("abc")


# --- collect -------------------------------------------------------------------------------------------------------


def test_collect_records_found_and_not_found() -> None:
    def lookup(sid: str) -> int | None:
        if sid == "gone":
            raise NotFound(404)
        return {"a": 1000, "b": None}[sid]

    durations: fetch_durations.Durations = {}
    saves: list[dict] = []
    assert collect(["a", "b", "gone"], durations, lookup, lambda d: saves.append(dict(d))) == (1, 1, 1)
    assert durations == {"a": 1000}
    assert saves[-1] == durations


def test_collect_saves_progress_when_stopped() -> None:
    def lookup(sid: str) -> int:
        if sid == "b":
            raise Stop("Spotify asked to wait 86400s")
        return 1000

    durations: fetch_durations.Durations = {}
    saves: list[dict] = []
    assert collect(["a", "b", "c"], durations, lookup, lambda d: saves.append(dict(d))) == (1, 0, 0)
    assert saves == [{"a": 1000}]


def test_collect_saves_progress_on_any_exception() -> None:
    def lookup(sid: str) -> int:
        if sid == "b":
            raise RuntimeError("boom")
        return 1000

    saves: list[dict] = []
    with pytest.raises(RuntimeError):
        collect(["a", "b"], {}, lookup, lambda d: saves.append(dict(d)))
    assert saves == [{"a": 1000}]


def test_collect_saves_every_hundred(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch_durations, "SAVE_EVERY", 2)
    saves: list[int] = []
    collect(["a", "b", "c", "d", "e"], {}, lambda _: 1, lambda d: saves.append(len(d)))
    assert saves == [2, 4, 5]
