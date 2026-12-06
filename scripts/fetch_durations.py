"""Fill data/album-durations.json with each album's running time, from the Spotify Web API.

    SPOTIFY_CLIENT_ID=... SPOTIFY_CLIENT_SECRET=... python3 scripts/fetch_durations.py

For every album in data/albums-stats.json without a duration yet, it fetches the album from
Spotify (client-credentials flow, no user sign-in) and sums its tracks' duration_ms, following
the track list's pages for albums with more than 50 tracks. Since February 2026, development-mode
apps can't fetch several albums in one call, so it's one call per album (plus one per extra page
of tracks).

Without the two environment variables it does nothing. An album that fails is skipped and tried
again next run; this script never fails the sync.
"""
import base64
import collections
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATS = ROOT / "data" / "albums-stats.json"
DURATIONS = ROOT / "data" / "album-durations.json"

API = "https://api.spotify.com/v1"
TOKEN_URL = "https://accounts.spotify.com/api/token"
MAX_WAIT = 120  # if Spotify asks us to wait longer than this, stop and finish next run
STATUS = collections.Counter()


class Stop(Exception):
    """Spotify wants a long pause, or the credentials are wrong: keep what we have."""


class Client:
    def __init__(self, client_id, client_secret):
        self.basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
        self.token, self.expires = None, 0.0

    def _token(self):
        if self.token and time.time() < self.expires - 60:
            return self.token
        req = urllib.request.Request(
            TOKEN_URL, data=urllib.parse.urlencode({"grant_type": "client_credentials"}).encode(),
            headers={"Authorization": f"Basic {self.basic}",
                     "Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                body = json.load(r)
        except urllib.error.HTTPError as e:
            raise Stop(f"couldn't get a Spotify token ({e.code}); check SPOTIFY_CLIENT_ID/SECRET")
        except (OSError, ValueError) as e:  # network trouble or a bad response: stop, keeping what we have
            raise Stop(f"couldn't get a Spotify token ({type(e).__name__}: {e})")
        if "access_token" not in body:
            raise Stop("Spotify's token response had no access_token")
        self.token, self.expires = body["access_token"], time.time() + body.get("expires_in", 3600)
        return self.token

    def get(self, url):
        """The JSON at url, or None if this one can't be had right now."""
        for attempt in range(4):
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {self._token()}"})
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    STATUS[r.status] += 1
                    return json.load(r)
            except urllib.error.HTTPError as e:
                STATUS[e.code] += 1
                if e.code == 401:  # token expired early: get a new one
                    self.token = None
                    continue
                if e.code == 429 or e.code >= 500:
                    after = e.headers.get("Retry-After") or ""
                    wait = int(after) if after.isdigit() else 5 * (attempt + 1)
                    if wait > MAX_WAIT:
                        raise Stop(f"Spotify asked for a {wait}s pause")
                    print(f"  {e.code}; waiting {wait}s", flush=True)
                    time.sleep(wait)
                    continue
                if e.code == 403:
                    raise Stop("Spotify refused the request (403); is the app's owner on Premium?")
                return None  # 400/404: a bad or withdrawn id
            except Stop:
                raise
            except Exception as e:  # network trouble, bad JSON, anything: skip this one
                STATUS[type(e).__name__] += 1
                time.sleep(2)
        return None

    def duration(self, spotify_id):
        album = self.get(f"{API}/albums/{urllib.parse.quote(spotify_id)}")
        if not album:
            return None
        tracks = album.get("tracks") or {}
        total = sum(t.get("duration_ms") or 0 for t in tracks.get("items") or [])
        nxt = tracks.get("next")
        while nxt:
            page = self.get(nxt)
            if not page:
                return None  # don't store a partial total
            total += sum(t.get("duration_ms") or 0 for t in page.get("items") or [])
            nxt = page.get("next")
        return total or None


def save(durations):
    DURATIONS.write_text(json.dumps(dict(sorted(durations.items())), indent=1) + "\n")


def main():
    cid, secret = os.environ.get("SPOTIFY_CLIENT_ID"), os.environ.get("SPOTIFY_CLIENT_SECRET")
    if not (cid and secret):
        unset = [n for n, v in (("SPOTIFY_CLIENT_ID", cid), ("SPOTIFY_CLIENT_SECRET", secret)) if not v]
        print(f"{' and '.join(unset)} not set as a repository secret; skipping album durations")
        return
    albums = json.loads(STATS.read_text())["albums"]
    durations = json.loads(DURATIONS.read_text()) if DURATIONS.exists() else {}
    todo = [a["spotifyId"] for a in albums if a.get("spotifyId") and not durations.get(a["spotifyId"])]
    print(f"{len(albums)} albums; {len(todo)} without a duration to look up", flush=True)

    client, found, failed = Client(cid, secret), 0, 0
    try:
        for i, sid in enumerate(todo, 1):
            ms = client.duration(sid)
            if ms:
                durations[sid] = ms
                found += 1
            else:
                failed += 1
            if i % 100 == 0:
                save(durations)
                print(f"  {i}/{len(todo)} albums, {found} durations found", flush=True)
    except Stop as e:
        print(f"Stopped early: {e}", flush=True)
    finally:  # keep every duration found so far, whatever stopped the run
        save(durations)
    print(f"{found} durations found, {failed} failed (tried again next run); "
          f"{len(durations)}/{len(albums)} albums now have one", flush=True)
    print("Responses: " + ", ".join(f"{k}: {v}" for k, v in STATUS.most_common()), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # the workflow step is continue-on-error, so failing here flags it without blocking the sync
        print(f"::warning::Duration lookup stopped early: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
