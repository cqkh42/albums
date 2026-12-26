# albums

A grid of every album cover in the [1001 Albums Generator](https://1001albumsgenerator.com) pool, with my own ratings, hosted as one Cloudflare Worker: static assets for the grid, plus a small API on D1 for ratings.

## Layout

- `site/`: the page, built by [Astro](https://astro.build) into `_site/` (`npm run build`), styled with [Tailwind](https://tailwindcss.com).
  - `pages/index.astro` and `components/Bar.astro`: the page shell and the bar of controls.
  - `client/main.ts`: loads the albums from `/api/albums` (so the page needs no rebuild when they change), and keeps the view, the bar and the URL in step. The rest of `client/` is:
    - `albums.ts` and `view.ts`: the albums as a plain list, and sorting, filtering and searching it. These never touch the page, and are tested in `view.test.ts`.
    - `grid.ts`: the tiles, drawn in the order it's given, and keyboard moves between them.
    - `bar.ts`: the order buttons, the size slider, folding away, and staying clear of a phone's keyboard.
    - `dialog.ts` and `Card.tsx`: the album card, a [Preact](https://preactjs.com) component, and opening, closing and linking to it.
    - `ratings.ts`: changes ratings and saves them. `account.ts` handles signing in, and `refresh.ts` fetches the ratings again when the app is reopened.
  - `styles/global.css`: colours and fonts (Tailwind's `@theme`), and the few styles utilities can't express.
  - `pages/manifest.webmanifest.ts` and `public/icons/`: let the site be added to a phone's home screen as an app (on iPhone, Share → Add to Home Screen; the icon there is `assets/apple-touch-icon.png`). There is no service worker, so it needs a connection.
  - `public/_headers`: the CSP, `nosniff`, and caching. The CSP allows no inline script or style, so the page uses no Astro islands: `dialog.ts` mounts the card itself.
- `src/`: the Worker. [Hono](https://hono.dev) serves `/api/*` and `/login`; everything else is the static grid.
  - `schema.ts`: the D1 tables, defined with [Drizzle](https://orm.drizzle.team). The single source of truth for the database.
  - `api.ts`: the types of what the API sends, shared with the page and its tests.
  - `validation.ts`: request validation with Zod.
  - `auth.ts`: the Cloudflare Access JWT check.
- `migrations/`: SQL migrations generated from `schema.ts` by drizzle-kit.
- `test/`: Worker tests (Vitest in the Workers runtime, on a local D1 with the migrations applied).
- `e2e/`: browser tests of the built page (Playwright, with a stand-in API).
- `scripts/sync_sql.py`: downloads the 1001 pool and project and syncs albums, stats and 1001 ratings into D1.
- `scripts/fetch_links.py`: finds Wikipedia links (Wikidata, then the 1001 album pages) for albums in D1 without one.
- `scripts/fetch_durations.py`: sums album track lengths from the Spotify Web API for albums in D1 without one.
- `scripts/_common.py`: what the three sync scripts share (D1 through `wrangler d1 execute`, SQL quoting, HTTP retries).
- `tests/`: pytest tests for the sync scripts, offline, on an in-memory SQLite built from `migrations/`.
- `pyproject.toml`: ruff and pytest settings for the Python scripts.
- `.github/workflows/sync-1001.yml`: weekly sync from the 1001 API into D1.
- `.github/workflows/ci.yml`: on every pull request, type checks, checks the migrations match the schema, runs the tests, and bundles the Worker; lints and tests the Python scripts.

## Data model

- `albums`: our own integer id; `spotify_id` is optional and unique. Title, artist, year, genres, styles, and `covers` (image URLs on Spotify's CDN for now).
- `lists`: curated lists. Only `1001albums` for now.
- `album_lists`: which albums are on which list, with that list's data (the 1001 id, page URL, votes, average rating, controversy).
- `ratings`: at most one per album. Whole stars 1–5 with `rated_at`, and a `favourite` flag; either can be set without the other, so a row has stars, a favourite, or both. An album with a row here can't be deleted (`ON DELETE RESTRICT`).
- `rating_imports`: albums whose 1001 rating the sync has already copied in (see below).
- `albums.apple_music_url` is retired and always empty; dropping the column would mean rebuilding `albums`.

CHECK constraints and foreign keys in D1 back up the API validation.

## API

Reads are public; writes live under `/api/admin`, which Cloudflare Access protects.

| Method | Path | |
| --- | --- | --- |
| GET | `/api/albums?list=1001albums` | Albums on a list, with covers, 1001 page `url`, Wikipedia link, running time, rating, favourite and `ratedAt` (404 for an unknown list). The edge keeps it for 60 s; a write clears it. |
| GET | `/api/me` | Who is signed in, whether they can rate, and the sign-in link |
| PUT | `/api/admin/ratings/:albumId` | `{"rating"?: 1-5, "favourite"?: bool}`, at least one. Whatever is left out is kept, and an unrated album can be a favourite; `rated_at` moves only when the stars change |
| DELETE | `/api/admin/ratings/:albumId` | Clear the stars (a favourite stays a favourite) |

### Access

The site and its ratings are public; only signed-in users can rate. One Access application (self-hosted) on `albums.jack.cooper-mcewan.com` covers two paths, `/login` and `/api/admin/*`, with an Allow policy for my email. Leave its *Cookie Path Attribute* off, so the sign-in cookie is sent across the whole site and the page can tell I'm signed in.

`/login` just redirects home once Access has signed you in. The Worker verifies the Access JWT itself (RS256, header on protected paths, `CF_Authorization` cookie elsewhere) against `ACCESS_TEAM_DOMAIN` and `ACCESS_AUD` in `wrangler.jsonc`. Until both are set, nobody can rate. Who can sign in is the Access policy's job, so keep it to my email. Every write is logged with the signed-in email.

### Previews and backups

Pull request previews (Workers Builds) bind `DB` to their own database, `albums-preview`, and have the Access vars blanked, so they can't read or write production. They call themselves "Albums PR" (`site/name.ts`), so one added to a home screen is easy to tell apart. The weekly sync applies migrations to it through `wrangler.preview-migrations.jsonc` and loads the same albums, with the 1001 ratings standing in for the site's.

Ratings are backed up by D1 Time Travel, which keeps point-in-time history (30 days on the Workers paid plan, 7 on free): `npx wrangler d1 time-travel restore albums --timestamp=...`. `ON DELETE RESTRICT` on `ratings` stops an album delete or table rebuild from taking ratings with it.

## Sync from 1001

The workflow runs every Monday and can be run by hand from the Actions tab. It applies pending migrations, upserts albums and stats, takes albums that left the pool off the list (keeping them and any rating), copies in 1001 ratings, then fills in missing Wikipedia links and running times. Everything is read from and written to D1 directly (`wrangler d1 execute`), nothing is kept in the repo, and every write goes to `albums-preview` too. It needs the repository secret `CLOUDFLARE_API_TOKEN` (Account > D1 > Edit) and the repository variable `CLOUDFLARE_ACCOUNT_ID`.

`scripts/sync_sql.py` writes the SQL; D1 runs each batch as one transaction, so the script makes sure no statement can fail it:

- **Albums are matched by Spotify id.** When an album's Spotify id changes upstream, 1001 keeps the album's own id (stored as `album_lists.external_id`), so the sync finds the album by that and gives it the new Spotify id. It keeps its own id, and with it its rating, link and running time. If another album already holds the new Spotify id, both are left as they are (nothing is deleted), and the list entry never collides.
- **One bad row can't fail the sync.** An album the database's CHECK constraints would refuse (blank title, year outside 1900–2100, negative votes, an average outside 0–5, a NaN) is skipped with a warning in the run log and stays on the list unchanged. A download of fewer than 1000 albums is refused outright, as a bad one.
- **Each 1001 rating is copied in once.** `rating_imports` records every album whose 1001 rating the sync has seen. A rating is copied in only for an album with no rating and no import record, so a rating made on the site always wins, and a rating cleared on the site stays cleared. A favourite with no stars gets the 1001 stars and stays a favourite.

The API has no Wikipedia link for most albums, so `scripts/fetch_links.py` looks them up into `albums.wikipedia_url` (never replacing one). Every run, for every album still without a link, it first asks Wikidata in bulk (items carrying the album's Spotify ID, P2205), then reads the album's 1001 page, one at a time in a random order for up to 20 minutes, slowing down on 429 and stopping on 403, since the site rate-limits hard. Albums it doesn't reach are tried again next run.

Album running times come from the Spotify Web API: `scripts/fetch_durations.py` sums each album's track lengths into `albums.duration_ms`, again only for albums without one. It uses a Spotify developer app (client-credentials flow) through the repository secret `SPOTIFY_CLIENT_SECRET` and `SPOTIFY_CLIENT_ID` (a repository variable or secret), and does nothing without them. Since February 2026 a development-mode app needs its owner on Spotify Premium and gets one call per album (no batch lookup) and a few hundred calls a day; when Spotify asks for a long pause the script stops and carries on next week.

Both lookup scripts write to D1 as they go and never fail the sync.

## Local development

```sh
npm install
echo "ALLOW_UNAUTHENTICATED_WRITES=true" > .dev.vars
npm run db:migrate:local
D1_LOCAL=1 python3 scripts/sync_sql.py   # fills the local database from the 1001 API
npm run build && npm run dev
npm test           # Worker tests, and the page's sorting and search
npm run test:page  # the built page in Chromium (once: npx playwright install chromium)
npm run typecheck
npm run lint       # Biome, for src/, test/, e2e/ and site/client/
pip install ruff==0.16.9 pytest==9.1.1
pytest && ruff check && ruff format --check   # sync script tests and lint
```

Change the schema in `src/schema.ts`, then `npm run db:generate` to write a migration. Merging it to main applies it to D1. The migration and the new Worker code deploy at the same moment, in no fixed order, so add a column in one merge and start reading it in a later one.
