import { zValidator } from '@hono/zod-validator';
import { eq, sql } from 'drizzle-orm';
import { type DrizzleD1Database, drizzle } from 'drizzle-orm/d1';
import { Hono } from 'hono';
import { html } from 'hono/html';
import { HTTPException } from 'hono/http-exception';
import { secureHeaders } from 'hono/secure-headers';
import { accessConfig, accessUser, devWrites, requireAccess } from './auth';
import type { AppEnv } from './env';
import { albumLists, albums, lists, ratings } from './schema';
import { albumIdParam, ratingBody } from './validation';

const DEFAULT_LIST = '1001albums';
/** How long the edge keeps /api/albums. A write clears it in the writer's data centre at once. */
const ALBUMS_EDGE_TTL = 60;

/** Turn a failed Zod check into a 400 with the issues listed. */
const invalid = (result: { success: boolean; error?: { issues: unknown[] } }) => {
  if (!result.success) {
    throw new HTTPException(400, {
      res: Response.json({ error: 'Invalid request', issues: result.error?.issues }, { status: 400 }),
    });
  }
};

/** One album's rating as the API returns it. */
const ratingOf = (db: DrizzleD1Database, albumId: number) =>
  db
    .select({
      albumId: ratings.albumId,
      spotifyId: albums.spotifyId,
      rating: ratings.rating,
      favourite: ratings.favourite,
      ratedAt: ratings.ratedAt,
    })
    .from(ratings)
    .innerJoin(albums, eq(albums.id, ratings.albumId))
    .where(eq(ratings.albumId, albumId));

/** The edge-cache key for the albums, independent of the query string the page used. */
const albumsCacheKey = (requestUrl: string) => new Request(new URL('/api/albums', requestUrl).toString());

const albumExists = async (db: DrizzleD1Database, albumId: number) =>
  (await db.select({ id: albums.id }).from(albums).where(eq(albums.id, albumId))).length > 0;

/** One album's place on one list: the list's slug, and for the Mercury Prize its year and whether it won. */
type ListEntry = { list: string; year?: number; winner?: boolean };

/** Read-only and public: anyone can see the albums and ratings. */
const api = new Hono<AppEnv>()
  /**
   * Every album on any list, once each, with its covers, links, running time, rating and the lists it's on:
   * the page draws its tiles from it. url is the album's 1001 page, if it's on that list.
   */
  .get('/albums', async (c) => {
    const key = albumsCacheKey(c.req.url);
    const cached = await caches.default.match(key);
    if (cached) return new Response(cached.body, cached);

    const db = drizzle(c.env.DB);
    const [rows, entries] = await Promise.all([
      db
        .select({
          id: albums.id,
          spotifyId: albums.spotifyId,
          title: albums.title,
          artist: albums.artist,
          year: albums.year,
          covers: albums.covers,
          wikipediaUrl: albums.wikipediaUrl,
          durationMs: albums.durationMs,
          rating: ratings.rating,
          favourite: ratings.favourite,
          ratedAt: ratings.ratedAt,
        })
        .from(albums)
        .leftJoin(ratings, eq(ratings.albumId, albums.id))
        .where(sql`EXISTS (SELECT 1 FROM ${albumLists} WHERE ${albumLists.albumId} = ${albums.id})`)
        .orderBy(albums.id),
      db
        .select({ albumId: albumLists.albumId, list: lists.slug, url: albumLists.url, year: albumLists.year, winner: albumLists.winner })
        .from(albumLists)
        .innerJoin(lists, eq(lists.id, albumLists.listId))
        .orderBy(albumLists.albumId, lists.id),
    ]);
    const onLists = new Map<number, { url: string | null; lists: ListEntry[] }>();
    for (const e of entries) {
      const a = onLists.get(e.albumId) ?? { url: null, lists: [] };
      if (e.list === DEFAULT_LIST) a.url = e.url;
      a.lists.push(e.list === 'mercury' ? { list: e.list, year: e.year ?? undefined, winner: e.winner } : { list: e.list });
      onLists.set(e.albumId, a);
    }
    const body = rows.map((r) => ({ ...r, url: onLists.get(r.id)?.url ?? null, lists: onLists.get(r.id)?.lists ?? [] }));

    // Browsers revalidate every time, so a rating shows on the next load; the edge holds it briefly.
    const res = c.json(body, 200, { 'Cache-Control': 'no-cache' });
    const forEdge = res.clone();
    forEdge.headers.set('Cache-Control', `public, s-maxage=${ALBUMS_EDGE_TTL}`);
    c.executionCtx.waitUntil(caches.default.put(key, forEdge));
    return res;
  })

  /** Whether someone is signed in and can rate, and where to sign in. loginUrl is null until Access is set up. */
  .get('/me', async (c) => {
    const user = await accessUser(c);
    return c.json(
      { user: user ?? null, canWrite: Boolean(user) || devWrites(c), loginUrl: accessConfig(c.env) ? '/login' : null },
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
    if (c.res.ok) c.executionCtx.waitUntil(caches.default.delete(albumsCacheKey(c.req.url)));
  })
  /**
   * Rate an album, change its rating, or set its favourite flag. favourite is kept when left out, and
   * favourite alone needs an existing rating. rated_at moves only when the stars change.
   */
  .put('/ratings/:albumId', zValidator('param', albumIdParam, invalid), zValidator('json', ratingBody, invalid), async (c) => {
    const db = drizzle(c.env.DB);
    const { albumId } = c.req.valid('param');
    const { rating, favourite } = c.req.valid('json');

    if (rating === undefined) {
      const [, [row]] = await db.batch([
        db.update(ratings).set({ favourite }).where(eq(ratings.albumId, albumId)),
        ratingOf(db, albumId),
      ]);
      if (row) {
        console.log(`${c.get('user')} set favourite=${favourite} on album ${albumId}`);
        return c.json(row);
      }
      if (!(await albumExists(db, albumId))) return c.json({ error: 'No such album' }, 404);
      return c.json({ error: 'Rate the album before marking it a favourite' }, 400);
    }

    if (!(await albumExists(db, albumId))) return c.json({ error: 'No such album' }, 404);
    const now = new Date().toISOString();
    const [, [row]] = await db.batch([
      db
        .insert(ratings)
        .values({ albumId, rating, favourite: favourite ?? false, ratedAt: now })
        .onConflictDoUpdate({
          target: ratings.albumId,
          set: {
            rating: sql`excluded.rating`,
            favourite: favourite === undefined ? sql`${ratings.favourite}` : sql`excluded.favourite`,
            ratedAt: sql`CASE WHEN ${ratings.rating} = excluded.rating THEN ${ratings.ratedAt} ELSE excluded.rated_at END`,
          },
        }),
      ratingOf(db, albumId),
    ]);
    console.log(`${c.get('user')} rated album ${albumId}: ${rating}${favourite === undefined ? '' : `, favourite=${favourite}`}`);
    return c.json(row);
  })

  .delete('/ratings/:albumId', zValidator('param', albumIdParam, invalid), async (c) => {
    const { albumId } = c.req.valid('param');
    await drizzle(c.env.DB).delete(ratings).where(eq(ratings.albumId, albumId));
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
