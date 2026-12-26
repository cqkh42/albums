import { zValidator } from '@hono/zod-validator';
import { and, eq, isNull, sql } from 'drizzle-orm';
import { type DrizzleD1Database, drizzle } from 'drizzle-orm/d1';
import { Hono } from 'hono';
import { html } from 'hono/html';
import { HTTPException } from 'hono/http-exception';
import { secureHeaders } from 'hono/secure-headers';
import { ALBUMS_EDGE_TTL, type AlbumRow, type Me, type RatingRow } from './api';
import { accessConfig, accessUser, devWrites, requireAccess } from './auth';
import type { AppEnv } from './env';
import { albumLists, albums, lists, ratings } from './schema';
import { albumIdParam, listQuery, ratingBody } from './validation';

const DEFAULT_LIST = '1001albums';

/** Turn a failed Zod check into a 400 with the issues listed. */
const invalid = (result: { success: boolean; error?: { issues: unknown[] } }) => {
  if (!result.success) {
    throw new HTTPException(400, {
      res: Response.json({ error: 'Invalid request', issues: result.error?.issues }, { status: 400 }),
    });
  }
};

/** One album's rating and favourite flag as the API returns them, or undefined for an unknown album. */
const ratingOf = async (db: DrizzleD1Database, albumId: number) => {
  const [row] = await db
    .select({
      albumId: albums.id,
      spotifyId: albums.spotifyId,
      rating: ratings.rating,
      favourite: ratings.favourite,
      ratedAt: ratings.ratedAt,
    })
    .from(albums)
    .leftJoin(ratings, eq(ratings.albumId, albums.id))
    .where(eq(albums.id, albumId));
  return row && ({ ...row, favourite: Boolean(row.favourite) } satisfies RatingRow);
};

/** The edge-cache key for one list's albums, independent of the query string the page used. */
const albumsCacheKey = (requestUrl: string, slug: string) =>
  new Request(new URL(`/api/albums?list=${encodeURIComponent(slug)}`, requestUrl).toString());

const albumExists = async (db: DrizzleD1Database, albumId: number) =>
  (await db.select({ id: albums.id }).from(albums).where(eq(albums.id, albumId))).length > 0;

/** Read-only and public: anyone can see the albums and ratings. */
const api = new Hono<AppEnv>()
  /** Every album on a list (default 1001albums), with its covers, links, running time and rating: the page draws its tiles from it. */
  .get('/albums', zValidator('query', listQuery, invalid), async (c) => {
    const slug = c.req.valid('query').list ?? DEFAULT_LIST;
    const key = albumsCacheKey(c.req.url, slug);
    const cached = await caches.default.match(key);
    if (cached) return new Response(cached.body, cached);

    const db = drizzle(c.env.DB);
    const [list] = await db.select({ id: lists.id }).from(lists).where(eq(lists.slug, slug));
    if (!list) return c.json({ error: 'No such list' }, 404);
    const rows: AlbumRow[] = await db
      .select({
        id: albums.id,
        spotifyId: albums.spotifyId,
        title: albums.title,
        artist: albums.artist,
        year: albums.year,
        covers: albums.covers,
        url: albumLists.url,
        wikipediaUrl: albums.wikipediaUrl,
        durationMs: albums.durationMs,
        rating: ratings.rating,
        favourite: ratings.favourite,
        ratedAt: ratings.ratedAt,
      })
      .from(albums)
      .innerJoin(albumLists, and(eq(albumLists.albumId, albums.id), eq(albumLists.listId, list.id)))
      .leftJoin(ratings, eq(ratings.albumId, albums.id))
      .orderBy(albums.id);

    // Browsers revalidate every time, so a rating shows on the next load; the edge holds it briefly.
    const res = c.json(rows, 200, { 'Cache-Control': 'no-cache' });
    const forEdge = res.clone();
    forEdge.headers.set('Cache-Control', `public, s-maxage=${ALBUMS_EDGE_TTL}`);
    c.executionCtx.waitUntil(caches.default.put(key, forEdge));
    return res;
  })

  /** Whether someone is signed in and can rate, and where to sign in. loginUrl is null until Access is set up. */
  .get('/me', async (c) => {
    const user = await accessUser(c);
    return c.json(
      { user: user ?? null, canWrite: Boolean(user) || devWrites(c), loginUrl: accessConfig(c.env) ? '/login' : null } satisfies Me,
      200,
      { 'Cache-Control': 'private, no-store' },
    );
  });

/** Writes, behind Cloudflare Access (/api/admin/* is an Access-protected path) and the Worker's own check. */
const admin = new Hono<AppEnv>()
  .use(requireAccess)
  // Every write changes what /api/albums returns, so drop the cached copy in this data centre.
  .use(async (c, next) => {
    await next();
    if (c.res.ok) c.executionCtx.waitUntil(caches.default.delete(albumsCacheKey(c.req.url, DEFAULT_LIST)));
  })
  /**
   * Rate an album, change its rating, or set its favourite flag; either can be sent without the other, and
   * whatever is left out is kept. rated_at moves only when the stars change.
   */
  .put('/ratings/:albumId', zValidator('param', albumIdParam, invalid), zValidator('json', ratingBody, invalid), async (c) => {
    const db = drizzle(c.env.DB);
    const { albumId } = c.req.valid('param');
    const { rating, favourite } = c.req.valid('json');
    if (!(await albumExists(db, albumId))) return c.json({ error: 'No such album' }, 404);

    if (rating !== undefined) {
      await db
        .insert(ratings)
        .values({ albumId, rating, favourite: favourite ?? false, ratedAt: new Date().toISOString() })
        .onConflictDoUpdate({
          target: ratings.albumId,
          set: {
            rating: sql`excluded.rating`,
            favourite: favourite === undefined ? sql`${ratings.favourite}` : sql`excluded.favourite`,
            ratedAt: sql`CASE WHEN ${ratings.rating} IS excluded.rating THEN ${ratings.ratedAt} ELSE excluded.rated_at END`,
          },
        });
    } else if (favourite) {
      await db
        .insert(ratings)
        .values({ albumId, rating: null, favourite: true, ratedAt: null })
        .onConflictDoUpdate({ target: ratings.albumId, set: { favourite: true } });
    } else {
      // An album with no stars keeps no row once it stops being a favourite.
      await db.batch([
        db.delete(ratings).where(and(eq(ratings.albumId, albumId), isNull(ratings.rating))),
        db.update(ratings).set({ favourite: false }).where(eq(ratings.albumId, albumId)),
      ]);
    }
    const parts = [rating !== undefined && `rating=${rating}`, favourite !== undefined && `favourite=${favourite}`];
    console.log(`${c.get('user')} set ${parts.filter(Boolean).join(', ')} on album ${albumId}`);
    return c.json(await ratingOf(db, albumId));
  })

  /** Clear an album's stars. A favourite stays a favourite. */
  .delete('/ratings/:albumId', zValidator('param', albumIdParam, invalid), async (c) => {
    const db = drizzle(c.env.DB);
    const { albumId } = c.req.valid('param');
    await db.batch([
      db.delete(ratings).where(and(eq(ratings.albumId, albumId), eq(ratings.favourite, false))),
      db.update(ratings).set({ rating: null, ratedAt: null }).where(eq(ratings.albumId, albumId)),
    ]);
    console.log(`${c.get('user')} cleared the rating on album ${albumId}`);
    return c.body(null, 204);
  });

/** Where /login sends someone once they're in: the view they signed in from (?to=), kept on this site. */
function returnTo(requestUrl: string, to: string | undefined) {
  if (!to?.startsWith('/') || to.startsWith('//') || to.startsWith('/\\')) return '/';
  try {
    const here = new URL(requestUrl);
    const there = new URL(to, here);
    return there.origin === here.origin ? there.pathname + there.search + there.hash : '/';
  } catch {
    return '/';
  }
}

const LOGIN_CSP = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'";

const app = new Hono<AppEnv>()
  // The Worker only answers /api/* and /login (run_worker_first); static files get theirs from _site/_headers.
  .use(
    secureHeaders({
      contentSecurityPolicy: { defaultSrc: ["'none'"], frameAncestors: ["'none'"], baseUri: ["'none'"] },
      crossOriginResourcePolicy: 'same-origin',
      referrerPolicy: 'strict-origin-when-cross-origin',
    }),
  )
  .route('/api/admin', admin)
  .route('/api', api)
  // An Access-protected path: by the time a request gets here, Access has signed the user in.
  // Without a valid token, Access isn't covering /login, so say so instead of bouncing home silently.
  .get('/login', async (c) => {
    if (await accessUser(c)) return c.redirect(returnTo(c.req.url, c.req.query('to')), 302);
    c.header('Content-Security-Policy', LOGIN_CSP);
    const host = new URL(c.req.url).host;
    return c.html(
      html`<!DOCTYPE html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Sign in</title>
<body style="font:15px/1.5 system-ui,sans-serif;background:#0e0e0f;color:#f1f1f2;max-width:34rem;margin:15vh auto;padding:0 20px">
<h1 style="font-size:20px">Sign-in isn't set up</h1>
<p>This page should be protected by Cloudflare Access, but the request reached the site without an Access sign-in.
Check that the Access application includes <code>${host}/login</code> and that its AUD tag matches the site's settings.</p>
<p><a style="color:inherit" href="/">Back to the albums</a></p>`,
      503,
    );
  })
  .all('/api/*', (c) => c.json({ error: 'Not found' }, 404))
  // Only /api/* and /login reach the Worker (run_worker_first); this is a fallback for anything else.
  .all('*', (c) => c.env.ASSETS.fetch(c.req.raw));

app.onError((err, c) => {
  if (err instanceof HTTPException) return err.res ?? c.json({ error: err.message }, err.status);
  console.error(err);
  return c.json({ error: 'Internal error' }, 500);
});

export default app;
