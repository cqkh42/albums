# albums

A grid of every album cover in the [1001 Albums Generator](https://1001albumsgenerator.com) pool, with my own ratings, hosted as one Cloudflare Worker: static assets for the grid, plus a small API on D1 for ratings.

## Layout

- `site/index.template.html` + `scripts/build.py`: render the static grid into `_site/index.html` from `data/albums-stats.json`.
- `src/`: the Worker. [Hono](https://hono.dev) serves `/api/*`; everything else is the static grid.
  - `schema.ts`: the D1 tables, defined with [Drizzle](https://orm.drizzle.team). The single source of truth for the database.
  - `validation.ts`: request validation with Zod, generated from the schema by `drizzle-zod`.
  - `auth.ts`: the Cloudflare Access JWT check.
- `migrations/`: SQL migrations generated from `schema.ts` by drizzle-kit.
- `test/`: Worker tests (Vitest in the Workers runtime, on a local D1 with the migrations applied).
- `data/`: snapshots of the 1001 API plus the looked-up links and durations, refreshed and committed by the weekly sync.
- `seed/` (generated, not committed): the SQL that `sync_sql.py` writes for D1.
- `scripts/sync_sql.py`: turns the 1001 snapshots in `data/` into idempotent SQL for D1.
- `scripts/fetch_durations.py`: sums album track lengths from the Spotify Web API into `data/album-durations.json`.
- `scripts/fetch_links.py`: reads Wikipedia and Apple Music links off the 1001 album pages into `data/album-links.json`.
- `.github/workflows/sync-1001.yml`: weekly sync from the 1001 API into D1.
- `.github/workflows/ci.yml`: on every pull request, type checks, checks the migrations match the schema, runs the tests, and bundles the Worker.

## Data model

- `albums`: our own integer id; `spotify_id` is optional and unique. Title, artist, year, genres, styles, and `covers` (image URLs on Spotify's CDN for now).
- `lists`: curated lists. Only `1001albums` for now.
- `album_lists`: which albums are on which list, with that list's data (the 1001 id, page URL, votes, average rating, controversy).
- `ratings`: at most one per album. Whole stars 1–5, a `favourite` flag, and `rated_at`.

CHECK constraints and foreign keys in D1 back up the API validation.

## API

Reads are public; writes live under `/api/admin`, which Cloudflare Access protects.

| Method | Path | |
| --- | --- | --- |
| GET | `/api/albums?list=1001albums` | Albums on a list, with rating and favourite |
| GET | `/api/ratings` | All ratings |
| GET | `/api/ratings/:albumId` | One rating (404 if unrated) |
| GET | `/api/me` | Who is signed in, whether they can rate, and the sign-in/out links |
| PUT | `/api/admin/ratings/:albumId` | `{"rating": 1-5, "favourite"?: bool}`; `favourite` is kept if left out, and `rated_at` moves only when the stars change |
| DELETE | `/api/admin/ratings/:albumId` | Remove a rating |

### Access

The site and its ratings are public; only signed-in users can rate. One Access application (self-hosted) on `albums.jack.cooper-mcewan.com` covers two paths, `/login` and `/api/admin/*`, with an Allow policy for my email. Leave its *Cookie Path Attribute* off, so the sign-in cookie is sent across the whole site and the page can tell I'm signed in.

`/login` just redirects home once Access has signed you in. The Worker verifies the Access JWT itself (header on protected paths, `CF_Authorization` cookie elsewhere) against `ACCESS_TEAM_DOMAIN` and `ACCESS_AUD` in `wrangler.jsonc`. Until both are set, nobody can rate.

## Sync from 1001

The workflow runs every Monday and can be run by hand from the Actions tab. It applies pending migrations, upserts albums and stats, takes albums that left the pool off the list (keeping them and any rating), adds 1001 ratings only for albums not yet rated here, and commits refreshed snapshots so the grid redeploys. It needs the repository secret `CLOUDFLARE_API_TOKEN` (Account > D1 > Edit) and the repository variable `CLOUDFLARE_ACCOUNT_ID`.

The API has no Wikipedia link for most albums, so `scripts/fetch_links.py` reads the Wikipedia and Apple Music links off each album's public 1001 page into `data/album-links.json`, which the sync stores in D1 (`albums.wikipedia_url`, `albums.apple_music_url`). For every album still without a Wikipedia link it first asks Wikidata in bulk (items carrying the album's Spotify ID, P2205), then reads 1001 pages one at a time for up to 20 minutes, slowing down on 429 and stopping on 403, since the site rate-limits hard. Albums it doesn't reach are tried again next run.

Album running times come from the Spotify Web API: `scripts/fetch_durations.py` sums each album's track lengths into `data/album-durations.json`, stored as `albums.duration_ms`, again only for albums without one. It uses a Spotify developer app (client-credentials flow) through the repository secret `SPOTIFY_CLIENT_SECRET` and `SPOTIFY_CLIENT_ID` (a repository variable or secret), and does nothing without them. Since February 2026 a development-mode app needs its owner on Spotify Premium and gets one call per album (no batch lookup), so the first run makes ~1100 calls.

## Local development

```sh
npm install
echo "ALLOW_UNAUTHENTICATED_WRITES=true" > .dev.vars
npm run db:migrate:local
python3 scripts/sync_sql.py
npx wrangler d1 execute albums --local --file seed/albums.sql
npx wrangler d1 execute albums --local --file seed/ratings.sql
python3 scripts/build.py && npm run dev
npm test           # Worker tests
npm run typecheck
```

Change the schema in `src/schema.ts`, then `npm run db:generate` to write a migration. Merging it to main applies it to D1. The migration and the new Worker code deploy at the same moment, in no fixed order, so add a column in one merge and start reading it in a later one.
