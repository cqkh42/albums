"""_common.py: D1 through wrangler, Retry-After, and fetch() retries."""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import subprocess
import urllib.request
from typing import Any

import pytest

import _common
from _common import (
    NotFound,
    OutOfTime,
    Stats,
    WaitTooLong,
    fetch,
    parse_retry_after,
)
from fakes import Clock, Opener, http_error, ok

NOW = dt.datetime(2026, 12, 7, 12, 0, 0, tzinfo=dt.UTC)


# --- D1 --------------------------------------------------------------------------------------------------------


def test_d1_query_flattens_wranglers_json(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Any, ...]] = []

    def fake(db: tuple[str, ...], *args: str, capture: bool = False) -> str:
        calls.append((db, args, capture))
        return json.dumps([{"results": [{"a": 1}, {"a": 2}], "success": True}, {"results": [{"a": 3}]}])

    monkeypatch.setattr(_common, "wrangler", fake)
    assert _common.d1_query("SELECT a") == [{"a": 1}, {"a": 2}, {"a": 3}]
    assert calls == [(_common.PROD, ("--json", "--command", "SELECT a"), True)]


def test_d1_write_runs_on_both_databases_and_only_warns_for_preview(
    monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    ran: list[tuple[str, ...]] = []

    def fake(db: tuple[str, ...], *args: str, capture: bool = False) -> str:
        ran.append(db)
        assert pathlib.Path(args[-1]).read_text() == "SELECT 1;\nSELECT 2;\n"
        if db == _common.PREVIEW:
            raise subprocess.CalledProcessError(1, "wrangler")
        return ""

    monkeypatch.setattr(_common, "wrangler", fake)
    monkeypatch.delenv("D1_LOCAL", raising=False)
    _common.d1_write(["SELECT 1;", "SELECT 2;"])
    assert ran == [_common.PROD, _common.PREVIEW]
    assert "::warning::Preview database not updated" in capsys.readouterr().out
    _common.d1_write([])  # nothing to run
    assert len(ran) == 2


def test_d1_write_locally_skips_preview(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[tuple[str, ...]] = []
    monkeypatch.setattr(_common, "wrangler", lambda db, *args, capture=False: ran.append(db) or "")
    monkeypatch.setenv("D1_LOCAL", "1")
    _common.d1_write(["SELECT 1;"])
    assert ran == [_common.PROD]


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
