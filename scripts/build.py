"""Render the album cover grid into _site/index.html from data/albums-stats.json.

The page is plain pre-rendered HTML: no JavaScript, no runtime fetch of the 800 KB
data file. Each tile lazy-loads its cover and lets the browser pick a size from srcset.
"""
import html
import json
import pathlib
import shutil

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "albums-stats.json"
TEMPLATE = ROOT / "site" / "index.template.html"
OUT = ROOT / "_site"


def tile(album, eager):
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
        loading = "eager" if eager else "lazy"
        img = (f'<img src="{esc(src)}" srcset="{srcset}" sizes="(max-width: 600px) 34vw, 160px" '
               f'width="300" height="300" alt="{esc(label)}" loading="{loading}" decoding="async">')
    else:
        img = f'<span class="missing">{esc(name)}</span>'
    href = album.get("globalReviewsUrl") or "#"
    return f'<li><a href="{esc(href)}" title="{esc(label)}">{img}</a></li>'


def main():
    albums = json.loads(DATA.read_text())["albums"]
    # The first screenful loads eagerly so the page paints straight away; the rest wait for scroll.
    tiles = "\n".join(tile(a, i < 24) for i, a in enumerate(albums))
    page = TEMPLATE.read_text().replace("{{COUNT}}", f"{len(albums):,}").replace("{{TILES}}", tiles)
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    (OUT / "index.html").write_text(page)
    print(f"Wrote {OUT / 'index.html'} with {len(albums)} albums")


if __name__ == "__main__":
    main()
