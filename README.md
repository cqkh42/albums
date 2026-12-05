# albums

A grid of every album cover in the [1001 Albums Generator](https://1001albumsgenerator.com) pool, hosted as a Cloudflare Worker with static assets.

- `data/albums-stats.json`: snapshot of `GET /api/v1/albums/stats`, refreshed by `.github/workflows/fetch-1001.yml` (run it from the Actions tab).
- `scripts/build.py`: renders `site/index.template.html` into `_site/index.html`. Run `python scripts/build.py` and open the file to preview locally.
- `wrangler.jsonc`: Cloudflare config. Workers Builds runs `scripts/build.py` and deploys `_site/` on every push to `main`.
