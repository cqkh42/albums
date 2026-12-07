"""Render the album cover grid into _site/ from data/albums-stats.json.

The tiles are pre-rendered HTML (no runtime fetch of the 800 KB data file); site/app.js
shuffles them on load and handles sorting and zoom. Ratings come from the Worker's /api at
runtime, matched to tiles by Spotify id. Each tile lazy-loads its cover and lets the browser
pick a size from srcset.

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

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "albums-stats.json"
# The project history carries each generated album's Wikipedia URL; the stats pool doesn't.
PROJECT = ROOT / "data" / "project-cqkh42.json"
SITE = ROOT / "site"
TEMPLATE = SITE / "index.template.html"
OUT = ROOT / "_site"

# Covers are mostly on Spotify's CDN; a few come from Wikimedia or Apple.
HOSTS_COVER = ("i.scdn.co", "upload.wikimedia.org", "*.mzstatic.com")


def sources(hosts):
    """CSP sources for hosts written as for safe_url ("*.example.org" covers example.org too)."""
    return " ".join(f"https://{h}" + (f" https://{h[2:]}" if h.startswith("*.") else "") for h in hosts)


# Everything comes from this origin except the covers.
CSP = "; ".join([
    "default-src 'self'",
    f"img-src 'self' {sources(HOSTS_COVER)}",
    "script-src 'self'",
    "style-src 'self'",
    "connect-src 'self'",
    "object-src 'none'",
    "frame-ancestors 'none'",
    "base-uri 'none'",
    "form-action 'none'",
])



def tile(album, wiki):
    images = sorted(album.get("images") or [], key=lambda i: i["width"])
    name = album.get("name", "")
    artist = album.get("artist", "")
    year = (album.get("releaseDate") or "")[:4]
    label = f"{name} by {artist}" + (f" ({year})" if year else "")
    esc = lambda s: html.escape(s, quote=True)
    if images:
        # Default to the ~300px cover; srcset lets the browser drop to 64px or step up to 640px.
        src = next((i for i in images if i["width"] >= 250), images[-1])["url"]
        srcset = ", ".join(f'{esc(i["url"])} {i["width"]}w' for i in images)
        # sizes="auto" lets the browser size the download to the tile's real width at the
        # current zoom (Chromium); others fall back to 150px, which picks the 300px cover.
        img = (f'<img src="{esc(src)}" srcset="{srcset}" sizes="auto, 150px" '
               f'width="300" height="300" alt="{esc(label)}" loading="lazy" decoding="async">')
    else:
        img = f'<span class="missing">{esc(name)}</span>'
    href = album.get("globalReviewsUrl") or "#"
    data = (f'data-spotify="{esc(album.get("spotifyId") or "")}" '
            f'data-artist="{esc(artist)}" data-name="{esc(name)}" data-year="{esc(year)}"')
    if wiki.get(album.get("spotifyId")):
        data += f' data-wiki="{esc(wiki[album["spotifyId"]])}"'
    return f'<li {data}><a href="{esc(href)}" title="{esc(label)}">{img}</a></li>'


def asset(path, out_dir):
    """Copy a file into _site/assets/ as name.<hash>.ext and return its URL path."""
    digest = hashlib.sha256(path.read_bytes()).hexdigest()[:10]
    name = f"{path.stem}.{digest}{path.suffix}"
    shutil.copyfile(path, out_dir / name)
    return f"/assets/{name}"


def headers():
    """Cloudflare's _headers file. Rules that match the same path add up (a header set by two rules
    is joined with a comma), so each Cache-Control comes from exactly one rule."""
    return "\n".join([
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
    ])


def main():
    albums = json.loads(DATA.read_text())["albums"]
    wiki = {}
    if PROJECT.exists():
        for h in json.loads(PROJECT.read_text()).get("history") or []:
            a = h.get("album") or {}
            if a.get("spotifyId") and a.get("wikipediaUrl"):
                wiki[a["spotifyId"]] = a["wikipediaUrl"]
    tiles = "\n".join(tile(a, wiki) for a in albums)

    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "assets").mkdir(parents=True)
    page = TEMPLATE.read_text()
    for marker, path in {"{{CSS}}": SITE / "app.css", "{{JS}}": SITE / "app.js", "{{FAVICON}}": SITE / "favicon.png"}.items():
        page = page.replace(marker, asset(path, OUT / "assets"))
    left = set(re.findall(r"{{\w+}}", page)) - {"{{TILES}}"}
    if left:
        raise SystemExit(f"Unfilled placeholders in {TEMPLATE}: {', '.join(sorted(left))}")
    (OUT / "index.html").write_text(page.replace("{{TILES}}", tiles))
    (OUT / "_headers").write_text(headers())
    print(f"Wrote {OUT / 'index.html'} with {len(albums)} albums, the assets, and _headers")


if __name__ == "__main__":
    main()
