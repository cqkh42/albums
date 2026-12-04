# albums

A grid of every album cover in the [1001 Albums Generator](https://1001albumsgenerator.com) pool, published with GitHub Pages.

- `data/albums-stats.json`: snapshot of `GET /api/v1/albums/stats`, refreshed by `.github/workflows/fetch-1001.yml` (run it from the Actions tab).
- `scripts/build.py`: renders `site/index.template.html` into `_site/index.html`. Run `python scripts/build.py` and open the file to preview locally.
- `.github/workflows/static.yml`: builds and deploys `_site/` to Pages on every push to `main`.
