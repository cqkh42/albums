"""Fill data/album-links.json with each album's Wikipedia and Apple Music links.

    python3 scripts/fetch_links.py

The 1001 stats pool has no Wikipedia link, and the project history only has one for albums
already generated. For every album in data/albums-stats.json still without a Wikipedia link
(new albums, and ones not found last time), this looks in three places, cheapest first:

1. the project history (no request at all);
2. Wikidata, in bulk: albums whose Wikidata item carries their Spotify album ID (P2205) and has an
   English Wikipedia article, a few hundred albums per query;
3. the album's public page on 1001albumsgenerator.com, which links to Wikipedia and Apple Music.
   The site rate-limits hard (it answered 429 then 403 to 4 parallel requests), so pages are read
   one at a time, slowing down on 429, stopping for the run on 403 (blocked), and stopping after
   PAGE_BUDGET seconds. Whatever isn't reached is tried again next run.

The script saves as it goes and never fails the sync. The weekly workflow commits the file, so
each album is normally looked up once.
"""
import collections
import html
import json
import pathlib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATS = ROOT / "data" / "albums-stats.json"
PROJECT = ROOT / "data" / "project-cqkh42.json"
LINKS = ROOT / "data" / "album-links.json"

USER_AGENT = "album-links-sync/1.0 (weekly GitHub Actions job; https://github.com/cqkh42/albums)"
WIKIDATA = "https://query.wikidata.org/sparql"
WIKIDATA_BATCH = 300
PAGE_DELAY = 4.0      # seconds between 1001 pages, doubled after each 429 (up to MAX_DELAY)
MAX_DELAY = 60.0
PAGE_BUDGET = 20 * 60  # seconds of page reading per run
PAGE = re.compile(r"^https://1001albumsgenerator\.com/albums/[^/?#]+/[^/?#]+$")
WIKI = re.compile(r"""href=["'](https://[a-z-]+\.wikipedia\.org/wiki/[^"'\s]+)["']""")
APPLE = re.compile(r"""href=["'](https://music\.apple\.com/[^"'\s]+)["']""")
STATUS = collections.Counter()


class Blocked(Exception):
    """The site has stopped serving us for now."""


def find(pattern, page):
    m = pattern.search(page)
    return html.unescape(m.group(1)) if m else None


def save(links):
    LINKS.write_text(json.dumps(dict(sorted(links.items())), indent=1, ensure_ascii=False) + "\n")


def missing(albums, links):
    return [a for a in albums if a.get("spotifyId") and not (links.get(a["spotifyId"]) or {}).get("wikipedia")]


def from_history(links):
    if not PROJECT.exists():
        return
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


def from_wikidata(todo, links):
    """English Wikipedia articles for Spotify album IDs, via Wikidata. Returns how many it found."""
    found = 0
    ids = [a["spotifyId"] for a in todo if re.fullmatch(r"[0-9A-Za-z]{22}", a["spotifyId"])]
    for start in range(0, len(ids), WIKIDATA_BATCH):
        values = " ".join(f'"{i}"' for i in ids[start:start + WIKIDATA_BATCH])
        query = ("SELECT ?sp ?article WHERE { VALUES ?sp { " + values + " } ?item wdt:P2205 ?sp . "
                 "?article schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> . }")
        req = urllib.request.Request(
            WIKIDATA, data=urllib.parse.urlencode({"query": query}).encode(),
            headers={"User-Agent": USER_AGENT, "Accept": "application/sparql-results+json",
                     "Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                rows = json.load(r)["results"]["bindings"]
            STATUS["wikidata 200"] += 1
        except Exception as e:
            STATUS[f"wikidata {getattr(e, 'code', type(e).__name__)}"] += 1
            print(f"  Wikidata query failed: {e}", flush=True)
            continue
        for row in rows:
            sid, url = row["sp"]["value"], row["article"]["value"]
            entry = links.setdefault(sid, {})
            if not entry.get("wikipedia"):
                entry["wikipedia"] = url
                found += 1
        time.sleep(1)
    return found


def fetch_page(url, delay):
    """(html or None, delay to use next). Raises Blocked on 403."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    for _ in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                STATUS[f"page {r.status}"] += 1
                return r.read().decode("utf-8", "replace"), delay
        except urllib.error.HTTPError as e:
            STATUS[f"page {e.code}"] += 1
            if e.code == 403:
                raise Blocked()
            if e.code == 429 or e.code >= 500:
                after = e.headers.get("Retry-After") or ""
                delay = min(delay * 2, MAX_DELAY)
                wait = min(int(after), 300) if after.isdigit() else delay * 2
                print(f"  {e.code}; waiting {wait:.0f}s, then one page every {delay:.0f}s", flush=True)
                time.sleep(wait)
                continue
            return None, delay  # 404 and the like: nothing to read
        except Exception as e:  # network trouble, a truncated response, anything: skip it
            STATUS[f"page {type(e).__name__}"] += 1
            time.sleep(5)
    return None, delay


def from_pages(todo, links):
    """Links read off the 1001 album pages. Returns (pages read, Wikipedia links found)."""
    todo = [a for a in todo if PAGE.match(a.get("globalReviewsUrl") or "")]
    read = found = 0
    delay, deadline = PAGE_DELAY, time.time() + PAGE_BUDGET
    for i, a in enumerate(todo):
        if time.time() > deadline:
            print(f"  page budget used up; {len(todo) - i} albums left for next run", flush=True)
            break
        if i:
            time.sleep(delay)
        try:
            page, delay = fetch_page(a["globalReviewsUrl"], delay)
        except Blocked:
            print(f"  403 from 1001albumsgenerator.com: blocked for now; {len(todo) - i} albums left "
                  "for next run", flush=True)
            break
        if page is None:
            continue
        read += 1
        entry = links.setdefault(a["spotifyId"], {})
        wiki, apple = find(WIKI, page), find(APPLE, page)
        if apple and not entry.get("appleMusic"):
            entry["appleMusic"] = apple
        if wiki:
            entry["wikipedia"] = wiki
            found += 1
        if read % 25 == 0:
            save(links)
            print(f"  {read} pages read, {found} Wikipedia links found", flush=True)
    return read, found


def main():
    albums = json.loads(STATS.read_text())["albums"]
    links = json.loads(LINKS.read_text()) if LINKS.exists() else {}
    from_history(links)
    todo = missing(albums, links)
    print(f"{len(albums)} albums; {len(todo)} without a Wikipedia link", flush=True)
    try:
        if todo:
            n = from_wikidata(todo, links)
            save(links)
            todo = missing(albums, links)
            print(f"Wikidata: {n} links found; {len(todo)} albums still without one", flush=True)
        if todo:
            read, n = from_pages(todo, links)
            print(f"1001 pages: {read} read, {n} links found", flush=True)
    finally:
        save(links)
        have = len(albums) - len(missing(albums, links))
        print(f"{have}/{len(albums)} albums now have a Wikipedia link", flush=True)
        print("Responses: " + ", ".join(f"{k}: {v}" for k, v in STATUS.most_common()), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # the workflow step is continue-on-error, so failing here flags it without blocking the sync
        print(f"::warning::Link lookup stopped early: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
