"""Render the album cover grid into _site/index.html from data/albums-stats.json.

The tiles are pre-rendered HTML (no runtime fetch of the 800 KB data file); a small
inline script shuffles them on load and handles sorting and zoom. Ratings come from the
Worker's /api at runtime, matched to tiles by Spotify id.
Each tile lazy-loads its cover and lets the browser pick a size from srcset.
"""
import html
import json
import pathlib
import shutil

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "albums-stats.json"
# The project history carries each generated album's Wikipedia URL; the stats pool doesn't.
PROJECT = ROOT / "data" / "project-cqkh42.json"
TEMPLATE = ROOT / "site" / "index.template.html"
OUT = ROOT / "_site"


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


def main():
    albums = json.loads(DATA.read_text())["albums"]
    wiki = {}
    if PROJECT.exists():
        for h in json.loads(PROJECT.read_text()).get("history") or []:
            a = h.get("album") or {}
            if a.get("spotifyId") and a.get("wikipediaUrl"):
                wiki[a["spotifyId"]] = a["wikipediaUrl"]
    tiles = "\n".join(tile(a, wiki) for a in albums)
    page = TEMPLATE.read_text().replace("{{TILES}}", tiles)
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    (OUT / "index.html").write_text(page)
    print(f"Wrote {OUT / 'index.html'} with {len(albums)} albums")


if __name__ == "__main__":
    main()
