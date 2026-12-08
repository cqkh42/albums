"""Pieces shared by the sync scripts: D1 access through wrangler, SQL quoting, HTTP with retries, response counts.

Standard library only: the weekly workflow runs these scripts on the runner's own python3.
"""

from __future__ import annotations

import collections
import datetime as dt
import email.utils
import http.client
import json
import math
import os
import pathlib
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent

STATS_URL = "https://1001albumsgenerator.com/api/v1/albums/stats"
PROJECT_URL = "https://1001albumsgenerator.com/api/v1/projects/cqkh42"
LIST = "1001albums"
USER_AGENT = "albums-sync/1.0 (weekly GitHub Actions job; https://github.com/cqkh42/albums)"

# A Wikipedia article URL, in the shape the albums.wikipedia_url CHECK allows.
WIKI_URL = re.compile(r"https://[a-z-]+\.wikipedia\.org/wiki/\S+")

# The databases, as `wrangler d1 execute` arguments: the live one, and albums-preview for pull request previews.
PROD = ("albums",)
PREVIEW = ("PREVIEW_DB", "--config", "wrangler.preview-migrations.jsonc")
WRANGLER_TIMEOUT = 600


class Stats(collections.Counter[str]):
    """Counts of responses (or anything else) seen during one run."""

    def summary(self) -> str:
        return ", ".join(f"{k}: {v}" for k, v in self.most_common()) or "none"


# --- SQL values ---------------------------------------------------------------------------------------------

# C0 control characters and DEL, apart from tab, newline and carriage return: never wanted in a title,
# and NUL cuts a string short in some SQLite tooling.
CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_text(s: str) -> str:
    return CONTROL_CHARS.sub("", s)


def q(v: object) -> str:
    """Quote a value as an SQL literal. Lists and dicts become JSON text. Refuses NaN and infinities."""
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if not math.isfinite(v):
            raise ValueError(f"{v!r} has no SQL literal")
        return repr(v)
    if not isinstance(v, str):
        v = json.dumps(v, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return "'" + clean_text(v).replace("'", "''") + "'"


# --- D1 -----------------------------------------------------------------------------------------------------


def local() -> bool:
    """D1_LOCAL=1 points the scripts at wrangler's local database (for `npm run dev`) instead of the remote ones."""
    return os.environ.get("D1_LOCAL") == "1"


def wrangler(db: tuple[str, ...], *args: str, capture: bool = False) -> str:
    """Run `wrangler d1 execute`. Remotely it needs CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID."""
    name, *config = db
    where = "--local" if local() else "--remote"
    cmd = ["npx", "--no-install", "wrangler", "d1", "execute", name, where, "--yes", *config, *args]
    done = subprocess.run(
        cmd, cwd=ROOT, check=True, text=True, timeout=WRANGLER_TIMEOUT, stdout=subprocess.PIPE if capture else None
    )
    return done.stdout or ""


def preview_only() -> bool:
    """D1_PREVIEW_ONLY=1 points the scripts at albums-preview alone (a manual run from a pull request's branch)."""
    return os.environ.get("D1_PREVIEW_ONLY") == "1"


def d1_query(sql: str, db: tuple[str, ...] | None = None) -> list[dict[str, Any]]:
    """The rows a read-only query returns (from the live database unless told otherwise)."""
    db = db or (PREVIEW if preview_only() else PROD)
    out = json.loads(wrangler(db, "--json", "--command", sql, capture=True))
    return [row for result in out for row in result.get("results") or []]


def d1_run(statements: list[str], db: tuple[str, ...] = PROD) -> None:
    """Run statements as one file, which D1 runs as one transaction: one failing statement undoes them all."""
    if not statements:
        return
    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / "sync.sql"
        path.write_text("\n".join(statements) + "\n", encoding="utf-8")
        wrangler(db, "--file", str(path))


def d1_write(statements: list[str]) -> None:
    """Run statements on the live database, then on the preview one. A preview failure only warns."""
    if preview_only():
        d1_run(statements, PREVIEW)
        return
    d1_run(statements, PROD)
    if local():
        return
    try:
        d1_run(statements, PREVIEW)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"::warning::Preview database not updated: {e}", flush=True)


# --- HTTP ---------------------------------------------------------------------------------------------------


class OutOfTime(Exception):
    """The run's time budget is spent (or a retry would overrun it)."""


class WaitTooLong(Exception):
    """The server asked us to wait longer than we're willing to."""

    def __init__(self, wait: float) -> None:
        super().__init__(f"asked to wait {wait:.0f}s")
        self.wait = wait


class NotFound(Exception):
    """The server says there is nothing at this URL (400, 404 or 410)."""

    def __init__(self, code: int) -> None:
        super().__init__(f"HTTP {code}")
        self.code = code


NOT_FOUND_CODES = frozenset({400, 404, 410})
RETRY = "retry"  # an on_http_error handler's answer: try again straight away


def parse_retry_after(value: str | None, now: dt.datetime | None = None) -> float | None:
    """Seconds to wait from a Retry-After header (delta-seconds or an HTTP date), or None if absent or unreadable."""
    value = (value or "").strip()
    if not value:
        return None
    if value.isdigit():
        return float(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if when.tzinfo is None:  # "-0000" dates parse naive; HTTP dates are always UTC
        when = when.replace(tzinfo=dt.UTC)
    now = now or dt.datetime.now(dt.UTC)
    return max(0.0, (when - now).total_seconds())


def fetch[T](
    make_request: Callable[[], urllib.request.Request],
    *,
    stats: Stats,
    label: str,
    parse: Callable[[bytes], T],
    attempts: int,
    backoff: Callable[[int], float],
    max_wait: float,
    deadline: float | None = None,
    on_http_error: Callable[[urllib.error.HTTPError], str | None] | None = None,
    timeout: float = 30,
    opener: Callable[..., Any] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> T | None:
    """GET (or POST) a URL with retries. Returns parse(body), or None once every attempt has failed.

    - 429 and 5xx are retried after the Retry-After the server sends, else backoff(attempt) seconds;
      a wait over max_wait raises WaitTooLong.
    - 400, 404 and 410 raise NotFound. Other 4xx return None.
    - Network errors and responses parse() rejects (ValueError) are retried after backoff(attempt).
    - on_http_error sees every HTTP error first: it may raise (to stop the run), return RETRY to retry at
      once (after fixing what was wrong, like an expired token), or return None for the rules above.
    - deadline is a clock() time: past it, or if a wait would cross it, OutOfTime is raised.
    - There's no wait after the last attempt.
    """
    opener = opener or urllib.request.urlopen
    for attempt in range(attempts):
        if deadline is not None and clock() >= deadline:
            raise OutOfTime()
        try:
            with opener(make_request(), timeout=timeout) as response:
                stats[f"{label} {response.status}"] += 1
                return parse(response.read())
        except urllib.error.HTTPError as e:
            stats[f"{label} {e.code}"] += 1
            if on_http_error is not None and on_http_error(e) == RETRY:
                continue
            if e.code in NOT_FOUND_CODES:
                raise NotFound(e.code) from None
            if e.code != 429 and e.code < 500:
                return None
            after = parse_retry_after(e.headers.get("Retry-After") if e.headers else None)
            wait = backoff(attempt) if after is None else after
            if wait > max_wait:
                raise WaitTooLong(wait) from None
        except (OSError, http.client.HTTPException, ValueError) as e:  # network trouble, truncated or bad body
            stats[f"{label} {type(e).__name__}"] += 1
            wait = backoff(attempt)
        if attempt == attempts - 1:
            break
        if deadline is not None and clock() + wait > deadline:
            raise OutOfTime()
        if wait > 0:
            print(f"  {label}: waiting {wait:.0f}s before trying again", flush=True)
            sleep(wait)
    return None


def download_json(url: str, stats: Stats | None = None) -> Any:
    """GET a JSON document (the 1001 API), with a few retries. Raises RuntimeError if it can't be had."""
    body = fetch(
        lambda: urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}),
        stats=stats if stats is not None else Stats(),
        label="1001 API",
        parse=json.loads,
        attempts=3,
        backoff=lambda attempt: 10.0 * (attempt + 1),
        max_wait=120,
        timeout=60,
    )
    if body is None:
        raise RuntimeError(f"Couldn't download {url}")
    return body
