# albums

A grid of every album cover in the [1001 Albums Generator](https://1001albumsgenerator.com) pool and on every [Mercury Prize](https://www.mercuryprize.com) shortlist, with my own ratings, hosted as one Cloudflare Worker: static assets for the grid, plus a small API on D1 for ratings.

## Layout

- `site/`: the page, built by [Astro](https://astro.build) into `_site/` (`npm run build`), styled with [Tailwind](https://tailwindcss.com).
  - `pages/index.astro` and `components/Bar.astro`: the page shell and the bar of controls.
  - `client/main.ts`: draws the tiles from `/api/albums`, so the page needs no rebuild when the albums change; sorting, search, zoom, keyboard moves and the URL.
  - `client/Card.tsx`: the album card, a [Preact](https://preactjs.com) component; `client/ratings.ts` holds the ratings and saves changes.
  - `styles/global.css`: colours and fonts (Tailwind's `@theme`), and the few styles utilities can't express.
  - `public/_headers`: the CSP, `nosniff`, and caching. The CSP allows no inline script or style, so the page uses no Astro islands: `main.ts` mounts the card itself.
- `src/`: the Worker. [Hono](https://hono.dev) serves `/api/*` and `/login`; everything else is the static grid.
  - `schema.ts`: the D1 tables, defined with [Drizzle](https://orm.drizzle.team). The single source of truth for the database.
  - `validation.ts`: request validation with Zod.
  - `auth.ts`: the Cloudflare Access JWT check.
- `migrations/`: SQL migrations generated from `schema.ts` by drizzle-kit.
- `test/`: Worker tests (Vitest in the Workers runtime, on a local D1 with the migrations applied).
- `scripts/sync_sql.py`: downloads the 1001 pool and project and syncs albums, stats and 1001 ratings into D1.
- `data/mercury.json`: every Mercury Prize shortlisted album, one per line, with its Spotify id. The list itself: edit it to fix a match.
- `scripts/sync_mercury.py`: makes D1's Mercury list match `data/mercury.json`.
- `scripts/draft_mercury.py`: adds a new year's shortlist (and winners) to `data/mercury.json` from Wikipedia, with Spotify's guesses.
- `scripts/watch_mercury.py`: lists the albums and winners in Wikipedia's Mercury Prize article that `data/mercury.json` lacks.
- `scripts/mercury.py`: what the Mercury scripts share (the file, name matching, the Wikipedia table, Spotify search).
- `scripts/fetch_links.py`: finds Wikipedia links (Wikidata, then the 1001 album pages) for albums in D1 without one.
- `scripts/fetch_durations.py`: sums album track lengths from the Spotify Web API for albums in D1 without one.
- `scripts/_common.py`: what the three sync scripts share (D1 through `wrangler d1 execute`, SQL quoting, HTTP retries).
- `tests/`: pytest tests for the sync scripts, offline, on an in-memory SQLite built from `migrations/`.
- `pyproject.toml`: ruff and pytest settings for the Python scripts.
- `.github/workflows/sync-1001.yml`: weekly sync from the 1001 API and `data/mercury.json` into D1.
- `.github/workflows/watch-mercury.yml`: on the 1st and 15th, opens an issue if Wikipedia's Mercury Prize article has albums or winners `data/mercury.json` lacks.
- `.github/workflows/draft-mercury.yml`: run by hand to draft new Mercury Prize entries into `data/mercury.json`.
- `.github/workflows/ci.yml`: on every pull request, type checks, checks the migrations match the schema, runs the tests, and bundles the Worker; lints and tests the Python scripts.

## Data model

- `albums`: our own integer id; `spotify_id` is optional and unique. Title, artist, year, genres, styles, and `covers` (image URLs on Spotify's CDN for now).
- `lists`: curated lists: `1001albums` and `mercury`.
- `album_lists`: which albums are on which list, with that list's data (the 1001 id, page URL, votes, average rating, controversy; the Mercury Prize year and `winner`).
- `ratings`: at most one per album. Whole stars 1–5, a `favourite` flag, and `rated_at`. An album with a rating can't be deleted (`ON DELETE RESTRICT`).
- `rating_imports`: albums whose 1001 rating the sync has already copied in (see below).
- `albums.apple_music_url` is retired and always empty; dropping the column would mean rebuilding `albums`.

CHECK constraints and foreign keys in D1 back up the API validation.

## API

Reads are public; writes live under `/api/admin`, which Cloudflare Access protects.

| Method | Path | |
| --- | --- | --- |
| GET | `/api/albums` | Every album on any list, once, with covers, 1001 page `url`, Wikipedia link, running time, rating, favourite, `ratedAt`, and `lists` (`[{list: "mercury", year: 2024, winner: true}, …]`). The edge keeps it for 60 s; a write clears it. |
| GET | `/api/me` | Who is signed in, whether they can rate, and the sign-in link |
| PUT | `/api/admin/ratings/:albumId` | `{"rating"?: 1-5, "favourite"?: bool}`, at least one. `favourite` is kept if left out; `favourite` alone needs an existing rating; `rated_at` moves only when the stars change |
| DELETE | `/api/admin/ratings/:albumId` | Remove a rating |

### Access

The site and its ratings are public; only signed-in users can rate. One Access application (self-hosted) on `albums.jack.cooper-mcewan.com` covers two paths, `/login` and `/api/admin/*`, with an Allow policy for my email. Leave its *Cookie Path Attribute* off, so the sign-in cookie is sent across the whole site and the page can tell I'm signed in.

`/login` just redirects home once Access has signed you in. The Worker verifies the Access JWT itself (RS256, header on protected paths, `CF_Authorization` cookie elsewhere) against `ACCESS_TEAM_DOMAIN` and `ACCESS_AUD` in `wrangler.jsonc`. Until both are set, nobody can rate. Who can sign in is the Access policy's job, so keep it to my email. Every write is logged with the signed-in email.

### Previews and backups

Pull request previews (Workers Builds) bind `DB` to their own database, `albums-preview`, and have the Access vars blanked, so they can't read or write production. The weekly sync applies migrations to it through `wrangler.preview-migrations.jsonc` and loads the same albums, with the 1001 ratings standing in for the site's.

Ratings are backed up by D1 Time Travel, which keeps point-in-time history (30 days on the Workers paid plan, 7 on free): `npx wrangler d1 time-travel restore albums --timestamp=...`. `ON DELETE RESTRICT` on `ratings` stops an album delete or table rebuild from taking ratings with it.

## Sync from 1001

The workflow runs every Monday and can be run by hand from the Actions tab. It applies pending migrations, upserts albums and stats, takes albums that left the pool off the list (keeping them and any rating), copies in 1001 ratings, then fills in missing Wikipedia links and running times. Everything is read from and written to D1 directly (`wrangler d1 execute`), nothing is kept in the repo, and every write goes to `albums-preview` too. It needs the repository secret `CLOUDFLARE_API_TOKEN` (Account > D1 > Edit) and the repository variable `CLOUDFLARE_ACCOUNT_ID`.

`scripts/sync_sql.py` writes the SQL; D1 runs each batch as one transaction, so the script makes sure no statement can fail it:

- **Albums are matched by Spotify id.** When an album's Spotify id changes upstream, 1001 keeps the album's own id (stored as `album_lists.external_id`), so the sync finds the album by that and gives it the new Spotify id. It keeps its own id, and with it its rating, link and running time. If another album already holds the new Spotify id, both are left as they are (nothing is deleted), and the list entry never collides.
- **One bad row can't fail the sync.** An album the database's CHECK constraints would refuse (blank title, year outside 1900–2100, negative votes, an average outside 0–5, a NaN) is skipped with a warning in the run log and stays on the list unchanged. A download of fewer than 1000 albums is refused outright, as a bad one.
- **Each 1001 rating is copied in once.** `rating_imports` records every album whose 1001 rating the sync has seen. A rating is copied in only for an album with no rating and no import record, so a rating made on the site always wins, and a rating cleared on the site stays cleared.

The API has no Wikipedia link for most albums, so `scripts/fetch_links.py` looks them up into `albums.wikipedia_url` (never replacing one). Every run, for every album still without a link, it first asks Wikidata in bulk (items carrying the album's Spotify ID, P2205), then reads the album's 1001 page, one at a time in a random order for up to 20 minutes, slowing down on 429 and stopping on 403, since the site rate-limits hard. Albums it doesn't reach are tried again next run.

Album running times come from the Spotify Web API: `scripts/fetch_durations.py` sums each album's track lengths into `albums.duration_ms`, again only for albums without one. It uses a Spotify developer app (client-credentials flow) through the repository secret `SPOTIFY_CLIENT_SECRET` and `SPOTIFY_CLIENT_ID` (a repository variable or secret), and does nothing without them. Since February 2026 a development-mode app needs its owner on Spotify Premium and gets one call per album (no batch lookup) and a few hundred calls a day; when Spotify asks for a long pause the script stops and carries on next week.

Both lookup scripts write to D1 as they go and never fail the sync.

## Mercury Prize

The Mercury Prize list lives in the repo, as `data/mercury.json`: one line per shortlisted album since 1992, with its year, whether it won, its artist and title (as Wikipedia writes them), its Spotify id (or `null` where Spotify has none) and its Wikipedia link. To fix a wrong or missing match, edit the line and commit; a push to main that changes the file loads it straight away.

`scripts/sync_mercury.py` runs in the weekly workflow, before the lookups, and makes the `mercury` list match the file. Each entry is keyed `2024-english-teacher-this-could-be-texas`. It goes to the album with its Spotify id (an album already in D1, most often a 1001 album so it keeps one tile and one rating, else a new one with Spotify's covers), or with no id, to an album in D1 with the same title and artist (written as loosely as "Roni Size" for "Roni Size & Reprazent"), else a new album with no cover. An entry whose album changes moves to the new one, keeping a rating where it can; one taken out of the file leaves the list, and an album left on no list, unrated, is deleted. Spotify is asked only for Spotify ids D1 doesn't have yet, so most weeks not at all.

New shortlists are added with `scripts/draft_mercury.py` (or the **Draft Mercury Prize entries** workflow). It reads the shortlists table in Wikipedia's Mercury Prize article, adds the albums the file lacks and takes the article's winners, and gives each new album the Spotify id Wikidata has for its Wikipedia article, else the one Spotify's search finds (editions, and a composer's name before a classical title, set aside), else from the artist's own albums on Spotify. `--retry` searches again for every album still without an id. For each miss it lists what Spotify offered. Check its guesses before committing.

`.github/workflows/watch-mercury.yml` reads the same Wikipedia table on the 1st and 15th of each month and, if it has albums or winners the file lacks, opens an issue naming them (or updates the open one), so a new shortlist or winner is noticed without anyone looking.

Running the workflow by hand from a pull request's branch applies that branch's migrations to `albums-preview` and runs the 1001 and Mercury syncs there only, so the preview can show it. It never touches the live database. Tick **reset_mercury** to clear the preview's Mercury list first (with the albums only it held, none of them rated) and load it again from the file.

## Local development

```sh
npm install
echo "ALLOW_UNAUTHENTICATED_WRITES=true" > .dev.vars
npm run db:migrate:local
D1_LOCAL=1 python3 scripts/sync_sql.py   # fills the local database from the 1001 API
npm run build && npm run dev
npm test           # Worker tests
npm run typecheck
npm run lint       # Biome, for src/, test/ and site/client/
pip install ruff==0.16.9 pytest==9.1.1
pytest && ruff check && ruff format --check   # sync script tests and lint
```

Change the schema in `src/schema.ts`, then `npm run db:generate` to write a migration. Merging it to main applies it to D1. The migration and the new Worker code deploy at the same moment, in no fixed order, so add a column in one merge and start reading it in a later one.
