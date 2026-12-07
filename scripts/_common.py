"""Pieces shared by the sync scripts: data paths, JSON files, HTTP with retries, and response counts.

Standard library only: the weekly workflow runs these scripts on the runner's own python3.
"""

from __future__ import annotations

import collections
import datetime as dt
import email.utils
import http.client
import json
import os
import pathlib
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
SEED = ROOT / "seed"
STATS_FILE = "albums-stats.json"
PROJECT_FILE = "project-cqkh42.json"
LINKS_FILE = "album-links.json"
DURATIONS_FILE = "album-durations.json"

# A Wikipedia article URL, in the shape the albums.wikipedia_url CHECK allows.
WIKI_URL = re.compile(r"https://[a-z-]+\.wikipedia\.org/wiki/\S+")

# How long a lookup that found nothing is remembered before the album is tried again.
RECHECK_AFTER = dt.timedelta(weeks=8)
CHECKED = "checked"  # key of the "looked, found nothing" date in album-links.json and album-durations.json


class Stats(collections.Counter[str]):
    """Counts of responses (or anything else) seen during one run."""

    def summary(self) -> str:
        return ", ".join(f"{k}: {v}" for k, v in self.most_common()) or "none"


# --- JSON files -------------------------------------------------------------------------------------------


def load_json[T](path: pathlib.Path, default: T | None = None) -> Any | T:
    """The parsed JSON at path, or default if the file doesn't exist."""
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def atomic_write_text(path: pathlib.Path, text: str) -> None:
    """Write text to path so a reader (or a killed run) sees the old file or the new one, never half of one."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)  # mkstemp makes the file 0600
        os.replace(tmp, path)
    except BaseException:
        pathlib.Path(tmp).unlink(missing_ok=True)
        raise


def atomic_write_json(path: pathlib.Path, data: Any) -> None:
    """Write data as stable, diff-friendly JSON (sorted keys, one space indent), atomically."""
    atomic_write_text(path, json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True) + "\n")


# --- Remembering lookups that found nothing ------------------------------------------------------------------


def checked_on(entry: object) -> dt.date | None:
    """The date in an entry's "checked" marker, or None if it has none (or an unreadable one)."""
    if not isinstance(entry, Mapping):
        return None
    try:
        return dt.date.fromisoformat(entry.get(CHECKED) or "")
    except (TypeError, ValueError):
        return None


def recently_checked(entry: object, today: dt.date) -> bool:
    """Whether a lookup found nothing for this entry less than RECHECK_AFTER ago."""
    when = checked_on(entry)
    return when is not None and today - when < RECHECK_AFTER


# --- Spotify id changes ------------------------------------------------------------------------------------


def renamed_spotify_ids(old_albums: list[dict[str, Any]], new_albums: list[dict[str, Any]]) -> dict[str, str]:
    """{old Spotify id: new Spotify id} for albums whose 1001 id stayed while their Spotify id changed."""
    before = {a.get("id"): a.get("spotifyId") for a in old_albums if a.get("id") and a.get("spotifyId")}
    return {
        before[a["id"]]: a["spotifyId"]
        for a in new_albums
        if a.get("id") in before and a.get("spotifyId") and before[a["id"]] != a["spotifyId"]
    }


def follow_renames[T](entries: dict[str, T], renames: Mapping[str, str]) -> int:
    """Move each entry to its album's new Spotify id, unless the new id already has one. Returns how many moved."""
    moved = 0
    for old, new in renames.items():
        if old in entries and new not in entries:
            entries[new] = entries.pop(old)
            moved += 1
    return moved


def committed_albums(path: pathlib.Path) -> list[dict[str, Any]]:
    """The albums in the last committed version of a stats snapshot, or [] if git can't say.

    The weekly workflow downloads a fresh snapshot over the committed one, so the committed one is last
    week's: comparing the two shows which albums' Spotify ids changed.
    """
    try:
        rel = path.resolve().relative_to(ROOT)
        out = subprocess.run(
            ["git", "show", f"HEAD:{rel.as_posix()}"],
            cwd=ROOT,
            capture_output=True,
            check=True,
            timeout=60,
        ).stdout
        albums = json.loads(out)["albums"]
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return []
    return albums if isinstance(albums, list) else []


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
