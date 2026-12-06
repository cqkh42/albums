# albums

A grid of every album cover in the [1001 Albums Generator](https://1001albumsgenerator.com) pool, with my own ratings, hosted as one Cloudflare Worker: static assets for the grid, plus a small API on D1 for ratings.

## Layout

- `site/index.template.html` + `scripts/build.py`: render the static grid into `_site/index.html` from `data/albums-stats.json`.
- `src/`: the Worker. [Hono](https://hono.dev) serves `/api/*`; everything else is the static grid.
  - `schema.ts`: the D1 tables, defined with [Drizzle](https://orm.drizzle.team). The single source of truth for the database.
  - `validation.ts`: request validation with Zod, generated from the schema by `drizzle-zod`.
  - `auth.ts`: the Cloudflare Access JWT check.
- `migrations/`: SQL migrations generated from `schema.ts` by drizzle-kit.
- `scripts/sync_sql.py`: turns the 1001 snapshots in `data/` into idempotent SQL for D1.
- `.github/workflows/sync-1001.yml`: weekly sync from the 1001 API into D1.

## Data model

- `albums`: our own integer id; `spotify_id` is optional and unique. Title, artist, year, genres, styles, and `covers` (image URLs on Spotify's CDN for now).
- `lists`: curated lists. Only `1001albums` for now.
- `album_lists`: which albums are on which list, with that list's data (the 1001 id, page URL, votes, average rating, controversy).
- `ratings`: at most one per album. Whole stars 1–5, a `favourite` flag, and `rated_at`.

CHECK constraints and foreign keys in D1 back up the API validation.

## API

| Method | Path | |
| --- | --- | --- |
| GET | `/api/albums?list=1001albums` | Albums on a list, with rating and favourite |
| GET | `/api/ratings` | All ratings |
| GET | `/api/ratings/:albumId` | One rating (404 if unrated) |
| PUT | `/api/ratings/:albumId` | `{"rating": 1-5, "favourite"?: bool}`; `favourite` is kept if left out, and `rated_at` moves only when the stars change |
| DELETE | `/api/ratings/:albumId` | Remove a rating |
| GET | `/api/me` | Who Access says you are, and whether you can write |

### Access

Set `ACCESS_TEAM_DOMAIN` (e.g. `https://<team>.cloudflareaccess.com`) and `ACCESS_AUD` (the Access application's Audience tag) in `wrangler.jsonc`. Then every `/api` request needs a valid Access JWT. Until both are set, the API is read-only.

## Sync from 1001

The workflow runs every Monday and can be run by hand from the Actions tab. It applies pending migrations, upserts albums and stats, takes albums that left the pool off the list (keeping them and any rating), adds 1001 ratings only for albums not yet rated here, and commits refreshed snapshots so the grid redeploys. It needs the repository secret `CLOUDFLARE_API_TOKEN` (Account > D1 > Edit) and the repository variable `CLOUDFLARE_ACCOUNT_ID`.

## Local development

```sh
npm install
echo "ALLOW_UNAUTHENTICATED_WRITES=true" > .dev.vars
npm run db:migrate:local
python3 scripts/sync_sql.py
npx wrangler d1 execute albums --local --file seed/albums.sql
npx wrangler d1 execute albums --local --file seed/ratings.sql
python3 scripts/build.py && npm run dev
```

Change the schema in `src/schema.ts`, then `npm run db:generate` to write a migration. Merging it to main applies it to D1.
