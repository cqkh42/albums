"""Build the site into _site/: the page, its assets, and _headers.

The page is a shell: site/app.js fetches the albums (with covers, links, running times and ratings) from the
Worker's /api/albums, which reads D1, and draws the tiles. So the page never needs rebuilding when the albums
change. app.js shuffles the tiles and handles sorting, search, zoom and the album card. Each tile lazy-loads
its cover and lets the browser pick a size from srcset.

The CSS, script and favicon are copied into _site/assets/ with a content hash in their names, so
they can be cached for a year; _site/_headers sets that, a short cache on the page itself, and a
Content-Security-Policy that allows no inline script or style.
"""

import hashlib
import pathlib
import re
import shutil

ROOT = pathlib.Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
TEMPLATE = SITE / "index.template.html"
OUT = ROOT / "_site"

# Covers are mostly on Spotify's CDN; a few come from Wikimedia or Apple.
HOSTS_COVER = ("i.scdn.co", "upload.wikimedia.org", "*.mzstatic.com")


def sources(hosts):
    """CSP sources for hosts ("*.example.org" covers example.org too)."""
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
    left = set(re.findall(r"{{\w+}}", page))
    if left:
        raise SystemExit(f"Unfilled placeholders in {TEMPLATE}: {', '.join(sorted(left))}")
    (OUT / "index.html").write_text(page)
    (OUT / "_headers").write_text(headers())
    print(f"Wrote {OUT / 'index.html'}, the assets, and _headers")


if __name__ == "__main__":
    main()
