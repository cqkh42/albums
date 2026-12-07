"""Render the album cover grid into _site/ from data/albums-stats.json.

The tiles are pre-rendered HTML (no runtime fetch of the 800 KB data file), so the page works,
and an album's card opens, before the Worker's /api answers. site/app.js shuffles the tiles on
load and handles sorting, search, zoom and the album card; ratings come from /api at runtime,
matched to tiles by Spotify id. Each tile lazy-loads its cover and lets the browser pick a size
from srcset.

The CSS, script and favicon are copied into _site/assets/ with a content hash in their names, so
they can be cached for a year; _site/_headers sets that, a short cache on the page itself, and a
Content-Security-Policy that allows no inline script or style.
"""

import hashlib
import html
import json
import pathlib
import re
import shutil
import unicodedata
from urllib.parse import urlsplit

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "albums-stats.json"
# The project history carries each generated album's Wikipedia URL; the stats pool doesn't.
PROJECT = ROOT / "data" / "project-cqkh42.json"
# Wikipedia links read off the 1001 album pages, and running times from Spotify (both by Spotify id).
LINKS = ROOT / "data" / "album-links.json"
DURATIONS = ROOT / "data" / "album-durations.json"
SITE = ROOT / "site"
TEMPLATE = SITE / "index.template.html"
OUT = ROOT / "_site"

# Hosts each kind of link may point at.
HOSTS_1001 = ("1001albumsgenerator.com",)
HOSTS_WIKI = ("*.wikipedia.org",)

# Covers are mostly on Spotify's CDN; a few come from Wikimedia or Apple.
HOSTS_COVER = ("i.scdn.co", "upload.wikimedia.org", "*.mzstatic.com")


def sources(hosts):
    """CSP sources for hosts written as for safe_url ("*.example.org" covers example.org too)."""
    return " ".join(f"https://{h}" + (f" https://{h[2:]}" if h.startswith("*.") else "") for h in hosts)


# Everything comes from this origin except the covers.
CSP = "; ".join(
    [
        "default-src 'self'",
        f"img-src 'self' {sources(HOSTS_COVER)}",
        "script-src 'self'",
        "style-src 'self'",
        "connect-src 'self'",
        "object-src 'none'",
        "frame-ancestors 'none'",
        "base-uri 'none'",
        "form-action 'none'",
    ]
)


def safe_url(url, hosts):
    """Return url if it is an https: URL on one of hosts, else None.

    A host written "*.example.org" matches example.org and any subdomain of it. URLs with
    credentials, an explicit port, whitespace or control characters are refused.
    """
    if not isinstance(url, str) or not url or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url):
        return None
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host or parts.username or parts.password or port is not None:
        return None
    for allowed in hosts:
        if allowed.startswith("*."):
            if host == allowed[2:] or host.endswith(allowed[1:]):
                return url
        elif host == allowed:
            return url
    return None


def slugify(text):
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def slugs(albums):
    """A readable, stable id for each album's #album/<slug> link: the 1001 slug ("rumours"),
    with the artist added where two albums share one ("third-portishead")."""
    base = [slugify(a.get("slug") or a.get("name")) or slugify(a.get("spotifyId")) for a in albums]
    counts = {}
    for b in base:
        counts[b] = counts.get(b, 0) + 1
    out, seen = [], set()
    for a, b in zip(albums, base, strict=True):
        s = b if counts[b] == 1 else f"{b}-{slugify(a.get('artist'))}".strip("-")
        if s in seen:  # still clashing (same title, same artist): fall back to the Spotify id
            s = slugify(a.get("spotifyId")) or f"{s}-{len(seen)}"
        seen.add(s)
        out.append(s)
    return out


def esc(s):
    return html.escape(str(s), quote=True)


def tile(album, slug, wiki, durations):
    images = sorted(
        (
            i
            for i in album.get("images") or []
            if safe_url(i.get("url"), HOSTS_COVER) and isinstance(i.get("width"), int)
        ),
        key=lambda i: i["width"],
    )
    name = album.get("name", "")
    artist = album.get("artist", "")
    year = (album.get("releaseDate") or "")[:4]
    label = f"{name} by {artist}" + (f" ({year})" if year else "")
    spotify = album.get("spotifyId") or ""
    if not re.fullmatch(r"[A-Za-z0-9]+", spotify):
        spotify = ""
    if images:
        # Default to the ~300px cover; srcset lets the browser drop to 64px or step up to 640px.
        src = next((i for i in images if i["width"] >= 250), images[-1])["url"]
        srcset = ", ".join(f"{esc(i['url'])} {i['width']}w" for i in images)
        # sizes="auto" lets the browser size the download to the tile's real width at the
        # current zoom (Chromium); others fall back to 150px, which picks the 300px cover.
        img = (
            f'<img src="{esc(src)}" srcset="{srcset}" sizes="auto, 150px" '
            f'width="300" height="300" alt="{esc(label)}" loading="lazy" decoding="async">'
        )
    else:
        img = f'<span class="missing"><span>{esc(name)}</span><span>{esc(artist)}</span></span>'
    href = safe_url(album.get("globalReviewsUrl"), HOSTS_1001) or "#"
    data = (
        f'data-spotify="{esc(spotify)}" data-slug="{esc(slug)}" '
        f'data-artist="{esc(artist)}" data-name="{esc(name)}" data-year="{esc(year)}"'
    )
    if wiki.get(spotify):
        data += f' data-wiki="{esc(wiki[spotify])}"'
    duration = durations.get(spotify)
    if isinstance(duration, int) and duration > 0:
        data += f' data-duration="{duration}"'
    return f'<li {data}><a href="{esc(href)}" title="{esc(label)}">{img}</a></li>'


def load(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def asset(path, out_dir):
    """Copy a file into _site/assets/ as name.<hash>.ext and return its URL path."""
    digest = hashlib.sha256(path.read_bytes()).hexdigest()[:10]
    name = f"{path.stem}.{digest}{path.suffix}"
    shutil.copyfile(path, out_dir / name)
    return f"/assets/{name}"


def headers():
    """Cloudflare's _headers file. Rules that match the same path add up (a header set by two rules
    is joined with a comma), so each Cache-Control comes from exactly one rule."""
    return "\n".join(
        [
            "/*",
            f"  Content-Security-Policy: {CSP}",
            "  X-Content-Type-Options: nosniff",
            "  Referrer-Policy: strict-origin-when-cross-origin",
            "",
            # The page names the current hashed assets, so browsers check it every time (a cheap 304
            # when nothing has changed) rather than keep one that points at files no longer deployed.
            "/",
            "  Cache-Control: public, max-age=0, must-revalidate",
            "/index.html",
            "  Cache-Control: public, max-age=0, must-revalidate",
            "",
            # A hashed name changes with its content, so these never need checking again.
            "/assets/*",
            "  Cache-Control: public, max-age=31536000, immutable",
            "",
        ]
    )


def main():
    albums = json.loads(DATA.read_text())["albums"]
    wiki = {}
    for sid, links in load(LINKS, {}).items():
        url = safe_url((links or {}).get("wikipedia"), HOSTS_WIKI)
        if url:
            wiki[sid] = url
    # The project history's links win over the scraped ones.
    for h in load(PROJECT, {}).get("history") or []:
        a = h.get("album") or {}
        url = safe_url(a.get("wikipediaUrl"), HOSTS_WIKI)
        if a.get("spotifyId") and url:
            wiki[a["spotifyId"]] = url
    durations = load(DURATIONS, {})
    tiles = "\n".join(tile(a, s, wiki, durations) for a, s in zip(albums, slugs(albums), strict=True))

    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "assets").mkdir(parents=True)
    page = TEMPLATE.read_text()
    assets = {
        "{{CSS}}": SITE / "app.css",
        "{{JS}}": SITE / "app.js",
        "{{FAVICON}}": SITE / "favicon.png",
        "{{TOUCH_ICON}}": SITE / "apple-touch-icon.png",
    }
    for marker, path in assets.items():
        page = page.replace(marker, asset(path, OUT / "assets"))
    left = set(re.findall(r"{{\w+}}", page)) - {"{{TILES}}"}
    if left:
        raise SystemExit(f"Unfilled placeholders in {TEMPLATE}: {', '.join(sorted(left))}")
    (OUT / "index.html").write_text(page.replace("{{TILES}}", tiles))
    (OUT / "_headers").write_text(headers())
    print(f"Wrote {OUT / 'index.html'} with {len(albums)} albums, the assets, and _headers")


if __name__ == "__main__":
    main()
