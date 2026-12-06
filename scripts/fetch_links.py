"""Fill data/album-links.json with each album's Wikipedia and Apple Music links.

    python3 scripts/fetch_links.py

The 1001 stats pool has no Wikipedia link, and the project history only has one for albums
already generated, but every album's public page on 1001albumsgenerator.com links to both.
So, for every album in data/albums-stats.json that has no Wikipedia link yet (new albums, and
albums whose page had none last time), this fetches its page and reads the links off it.

Links from the project history are taken first, without a fetch. Pages are fetched a few at a
time (backing off on 429/5xx), and a failed page is simply tried again next run: this script
never fails the sync. The weekly workflow commits the file, so each page is normally fetched once.
"""
import html
import collections
import json
import threading
import pathlib
from concurrent.futures import ThreadPoolExecutor, as_completed
import re
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATS = ROOT / "data" / "albums-stats.json"
PROJECT = ROOT / "data" / "project-cqkh42.json"
LINKS = ROOT / "data" / "album-links.json"

WORKERS = 4  # pages fetched at once
TRIES = 5
STATUS = collections.Counter()  # how each fetch attempt went, for the summary
_lock = threading.Lock()


def note(what):
    with _lock:
        STATUS[what] += 1


USER_AGENT = "Mozilla/5.0 (compatible; album-links-sync/1.0)"
PAGE = re.compile(r"^https://1001albumsgenerator\.com/albums/[^/?#]+/[^/?#]+$")
WIKI = re.compile(r"""href=["'](https://[a-z-]+\.wikipedia\.org/wiki/[^"'\s]+)["']""")
APPLE = re.compile(r"""href=["'](https://music\.apple\.com/[^"'\s]+)["']""")


def find(pattern, page):
    m = pattern.search(page)
    return html.unescape(m.group(1)) if m else None


# When the site says slow down, every worker waits, not just the one that was told.
_calm_until = [0.0]


def calm(seconds):
    with _lock:
        _calm_until[0] = max(_calm_until[0], time.time() + seconds)


def wait_for_calm():
    while (left := _calm_until[0] - time.time()) > 0:
        time.sleep(left)


def fetch(url):
    """The page's HTML, or None if it can't be had right now."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    for attempt in range(TRIES):
        wait_for_calm()
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                page = r.read().decode("utf-8", "replace")
                note(r.status)
                return page
        except urllib.error.HTTPError as e:
            note(e.code)
            if e.code == 404:
                return None
            if e.code in (403, 429) or e.code >= 500:
                # 403 too: a rate limiter in front of the site may answer that way.
                after = e.headers.get("Retry-After") or ""
                wait = min(int(after) if after.isdigit() else 15 * (attempt + 1), 120)
                print(f"  {e.code} on {url}; everyone waits {wait}s", flush=True)
                calm(wait)
                continue
            print(f"  {e.code} on {url}; skipped", flush=True)
            return None
        except Exception as e:  # network trouble, a truncated response, anything: skip it
            note(type(e).__name__)
            print(f"  {type(e).__name__}: {e} on {url}", flush=True)
            time.sleep(5)
    return None


def save(links):
    LINKS.write_text(json.dumps(dict(sorted(links.items())), indent=1, ensure_ascii=False) + "\n")


def main():
    albums = json.loads(STATS.read_text())["albums"]
    links = json.loads(LINKS.read_text()) if LINKS.exists() else {}

    # Free links from the project history first.
    if PROJECT.exists():
        for h in json.loads(PROJECT.read_text()).get("history") or []:
            a = h.get("album") or {}
            sid = a.get("spotifyId")
            if not sid:
                continue
            entry = links.setdefault(sid, {})
            if a.get("wikipediaUrl") and not entry.get("wikipedia"):
                entry["wikipedia"] = a["wikipediaUrl"]
            if a.get("appleMusicId") and not entry.get("appleMusic"):
                entry["appleMusic"] = f"https://music.apple.com/album/{a['appleMusicId']}"

    todo = [a for a in albums
            if a.get("spotifyId") and not (links.get(a["spotifyId"]) or {}).get("wikipedia")
            and PAGE.match(a.get("globalReviewsUrl") or "")]
    print(f"{len(albums)} albums; {len(todo)} without a Wikipedia link to look up", flush=True)

    found = failed = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        jobs = {pool.submit(fetch, a["globalReviewsUrl"]): a for a in todo}
        for i, job in enumerate(as_completed(jobs), 1):
            try:
                page = job.result()
                if page is None:
                    failed += 1
                else:
                    found += record(links, jobs[job], page)
            except Exception as e:
                failed += 1
                print(f"  skipped {jobs[job]['globalReviewsUrl']}: {e}", flush=True)
            if i % 100 == 0:
                save(links)
                print(f"  {i}/{len(todo)} pages, {found} Wikipedia links found", flush=True)

    save(links)
    have = sum(1 for a in albums if (links.get(a.get("spotifyId")) or {}).get("wikipedia"))
    print(f"{len(todo) - failed} pages read, {failed} failed (tried again next run); "
          f"{found} new Wikipedia links, {have}/{len(albums)} albums now have one", flush=True)
    print("Responses: " + ", ".join(f"{k}: {v}" for k, v in STATUS.most_common()), flush=True)


def record(links, a, page):
    """Store the links found on an album's page; 1 if it had a Wikipedia link."""
    entry = links.setdefault(a["spotifyId"], {})
    wiki, apple = find(WIKI, page), find(APPLE, page)
    if apple and not entry.get("appleMusic"):
        entry["appleMusic"] = apple
    if wiki:
        entry["wikipedia"] = wiki
        return 1
    return 0


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # never block the rest of the sync
        print(f"Link lookup stopped early: {e}", file=sys.stderr)
