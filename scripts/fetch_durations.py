"""Fill data/album-durations.json with each album's running time, from the Spotify Web API.

    SPOTIFY_CLIENT_ID=... SPOTIFY_CLIENT_SECRET=... python3 scripts/fetch_durations.py

For every album in data/albums-stats.json without a duration yet, it fetches the album from Spotify
(client-credentials flow, no user sign-in) and sums its tracks' duration_ms, following the track list's pages
for albums with more than 50 tracks. Since February 2026, development-mode apps can't fetch several albums in
one call, so it's one call per album (plus one per extra page of tracks), and Spotify allows only a few hundred
a day: past that it answers 429 with a Retry-After of about a day, and the script stops until next run.

album-durations.json maps a Spotify id to its running time in milliseconds. An album Spotify doesn't know
(400 or 404), or that has no track lengths, gets {"checked": "YYYY-MM-DD"} instead and isn't asked about again
for RECHECK_AFTER. When an album's Spotify id changes upstream, its entry moves to the new id.

Without the two environment variables it does nothing. An album that fails for any other reason is tried again
next run. The script saves as it goes (atomically) and never fails the sync.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from _common import (
    CHECKED,
    DATA,
    DURATIONS_FILE,
    RETRY,
    STATS_FILE,
    NotFound,
    OutOfTime,
    Stats,
    WaitTooLong,
    atomic_write_json,
    checked_on,
    committed_albums,
    fetch,
    follow_renames,
    load_json,
    recently_checked,
    renamed_spotify_ids,
)

API = "https://api.spotify.com/v1"
TOKEN_URL = "https://accounts.spotify.com/api/token"
MAX_WAIT = 120.0  # if Spotify asks us to wait longer than this, stop and finish next run
BUDGET = 25 * 60  # seconds per run; the workflow step times out at 30 minutes
ATTEMPTS = 4
TIMEOUT = 30
TOKEN_MARGIN = 60  # seconds before a token's expiry that a new one is fetched
DEFAULT_TOKEN_LIFETIME = 3600
SAVE_EVERY = 100  # albums

Durations = dict[str, int | dict[str, str]]


class Stop(Exception):
    """Spotify wants a long pause, the time is up, or the credentials are wrong: keep what we have."""


# --- Pure pieces --------------------------------------------------------------------------------------------


def normalize(raw: Mapping[str, Any]) -> Durations:
    """Only valid entries: a running time (a positive whole number), else a valid "checked" date."""
    durations: Durations = {}
    for sid, value in raw.items():
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            durations[sid] = value
        elif (when := checked_on(value)) is not None:
            durations[sid] = {CHECKED: when.isoformat()}
    return durations


def has_duration(durations: Durations, sid: str) -> bool:
    return isinstance(durations.get(sid), int)


def todo(albums: Iterable[Mapping[str, Any]], durations: Durations, today: dt.date) -> list[str]:
    """Spotify ids of albums without a running time that weren't found wanting lately."""
    return [
        a["spotifyId"]
        for a in albums
        if a.get("spotifyId")
        and not has_duration(durations, a["spotifyId"])
        and not recently_checked(durations.get(a["spotifyId"]), today)
    ]


def track_total(tracks: Mapping[str, Any]) -> int:
    return sum(t.get("duration_ms") or 0 for t in tracks.get("items") or [] if isinstance(t, Mapping))


def album_duration(album: Mapping[str, Any], get_page: Callable[[str], Mapping[str, Any] | None]) -> int | None:
    """The album's running time, following its track pages, or None if a page couldn't be had.

    A partial total is never returned. Raises NotFound if the album has no track lengths at all.
    """
    tracks = album.get("tracks") or {}
    total = track_total(tracks)
    nxt = tracks.get("next")
    while nxt:
        try:
            page = get_page(nxt)
        except NotFound:
            return None  # a track page vanishing is odd, not proof the album is gone: try again next run
        if not page:
            return None
        total += track_total(page)
        nxt = page.get("next")
    if total <= 0:
        raise NotFound(404)
    return total


# --- Requests -----------------------------------------------------------------------------------------------


class Client:
    """The Spotify Web API, with a client-credentials token. Raises Stop when the run should end."""

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        stats: Stats,
        deadline: float | None = None,
        **fetch_options: Any,
    ) -> None:
        self.basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
        self.stats = stats
        self.deadline = deadline
        self.fetch_options = fetch_options  # tests pass opener, sleep and clock
        self.clock: Callable[[], float] = fetch_options.get("clock", time.monotonic)
        self.token: str | None = None
        self.expires = 0.0

    def _fetch(self, make_request: Callable[[], urllib.request.Request], label: str, **kwargs: Any) -> Any:
        try:
            return fetch(
                make_request,
                stats=self.stats,
                label=label,
                parse=json.loads,
                attempts=ATTEMPTS,
                backoff=lambda attempt: 5.0 * (attempt + 1),
                max_wait=MAX_WAIT,
                deadline=self.deadline,
                timeout=TIMEOUT,
                **kwargs,
                **self.fetch_options,
            )
        except WaitTooLong as e:
            raise Stop(f"Spotify {e}") from e
        except OutOfTime as e:
            raise Stop("time budget used up") from e

    def _token(self) -> str:
        if self.token and self.clock() < self.expires - TOKEN_MARGIN:
            return self.token

        def refuse(e: urllib.error.HTTPError) -> None:
            raise Stop(f"couldn't get a Spotify token ({e.code}); check SPOTIFY_CLIENT_ID/SECRET")

        body = self._fetch(
            lambda: urllib.request.Request(
                TOKEN_URL,
                data=urllib.parse.urlencode({"grant_type": "client_credentials"}).encode(),
                headers={"Authorization": f"Basic {self.basic}", "Content-Type": "application/x-www-form-urlencoded"},
            ),
            "token",
            on_http_error=refuse,
        )
        if not isinstance(body, Mapping) or not isinstance(body.get("access_token"), str):
            raise Stop("couldn't get a Spotify token (no access_token in the response)")
        self.token = body["access_token"]
        self.expires = self.clock() + float(body.get("expires_in") or DEFAULT_TOKEN_LIFETIME)
        return self.token

    def get(self, url: str) -> Mapping[str, Any] | None:
        """The JSON at url, or None if it can't be had right now. Raises NotFound for 400/404."""

        def on_http_error(e: urllib.error.HTTPError) -> str | None:
            if e.code == 401:  # the token expired early: get a new one and go again
                self.token = None
                return RETRY
            if e.code == 403:
                raise Stop("Spotify refused the request (403); is the app's owner on Premium?")
            return None

        body = self._fetch(
            lambda: urllib.request.Request(url, headers={"Authorization": f"Bearer {self._token()}"}),
            "album",
            on_http_error=on_http_error,
        )
        return body if isinstance(body, Mapping) else None

    def duration(self, spotify_id: str) -> int | None:
        """The album's running time; None if it can't be had right now. Raises NotFound if Spotify has none."""
        album = self.get(f"{API}/albums/{urllib.parse.quote(spotify_id)}")
        return album_duration(album, self.get) if album else None


# --- Run ----------------------------------------------------------------------------------------------------


def collect(
    spotify_ids: list[str],
    durations: Durations,
    lookup: Callable[[str], int | None],
    save: Callable[[Durations], None],
    today: dt.date,
) -> tuple[int, int, int]:
    """Look up each album's running time into durations. Returns (found, none to find, failed).

    Saves every SAVE_EVERY albums, and always on the way out, whatever stops the run. Stop ends the run
    quietly; any other exception is raised after saving.
    """
    found = gone = failed = 0
    try:
        for i, sid in enumerate(spotify_ids, 1):
            try:
                ms = lookup(sid)
            except NotFound:
                durations[sid] = {CHECKED: today.isoformat()}
                gone += 1
            else:
                if ms:
                    durations[sid] = ms
                    found += 1
                else:
                    failed += 1
            if i % SAVE_EVERY == 0:
                save(durations)
                print(f"  {i}/{len(spotify_ids)} albums, {found} durations found", flush=True)
    except Stop as e:
        print(f"Stopped early: {e}", flush=True)
    finally:
        save(durations)
    return found, gone, failed


def main() -> None:
    stats_path, durations_path = DATA / STATS_FILE, DATA / DURATIONS_FILE
    albums = load_json(stats_path)["albums"]
    durations = normalize(load_json(durations_path, {}))
    today = dt.date.today()
    stats = Stats()

    def save(durations: Durations) -> None:
        atomic_write_json(durations_path, durations)

    # Even without credentials, so the file keeps following the albums.
    moved = follow_renames(durations, renamed_spotify_ids(committed_albums(stats_path), albums))
    if moved:
        save(durations)
        print(f"{moved} entries moved to their album's new Spotify id", flush=True)

    cid, secret = os.environ.get("SPOTIFY_CLIENT_ID"), os.environ.get("SPOTIFY_CLIENT_SECRET")
    if not (cid and secret):
        unset = [n for n, v in (("SPOTIFY_CLIENT_ID", cid), ("SPOTIFY_CLIENT_SECRET", secret)) if not v]
        print(f"{' and '.join(unset)} not set as a repository secret; skipping album durations")
        return
    ids = todo(albums, durations, today)
    print(f"{len(albums)} albums; {len(ids)} without a duration to look up", flush=True)

    client = Client(cid, secret, stats, deadline=time.monotonic() + BUDGET)
    found, gone, failed = collect(ids, durations, client.duration, save, today)
    have = sum(has_duration(durations, a["spotifyId"]) for a in albums if a.get("spotifyId"))
    print(
        f"{found} durations found, {gone} albums Spotify has none for (asked again in a few weeks), "
        f"{failed} failed (tried again next run); {have}/{len(albums)} albums now have one",
        flush=True,
    )
    print(f"Responses: {stats.summary()}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # the workflow step is continue-on-error, so failing here flags it without blocking the sync
        print(f"::warning::Duration lookup stopped early: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
