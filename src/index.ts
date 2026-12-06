import { zValidator } from '@hono/zod-validator';
import { and, eq, sql } from 'drizzle-orm';
import { drizzle } from 'drizzle-orm/d1';
import { Hono } from 'hono';
import { HTTPException } from 'hono/http-exception';
import { accessConfigured, accessUser, devWrites, requireAccess } from './auth';
import type { AppEnv } from './env';
import { albumLists, albums, lists, ratings } from './schema';
import { albumIdParam, listQuery, ratingBody } from './validation';

const ratingColumns = {
  albumId: ratings.albumId,
  spotifyId: albums.spotifyId,
  rating: ratings.rating,
  favourite: ratings.favourite,
  ratedAt: ratings.ratedAt,
};

/** Turn a failed Zod check into a 400 with the issues listed. */
const invalid = (result: { success: boolean; error?: { issues: unknown[] } }) => {
  if (!result.success) {
    throw new HTTPException(400, {
      res: Response.json({ error: 'Invalid request', issues: result.error?.issues }, { status: 400 }),
    });
  }
};

/** Read-only and public: anyone can see the albums and ratings. */
const api = new Hono<AppEnv>()
  /** Every album on a list (default 1001albums), with its rating if there is one. */
  .get('/albums', zValidator('query', listQuery, invalid), async (c) => {
    const db = drizzle(c.env.DB);
    const slug = c.req.valid('query').list ?? '1001albums';
    const rows = await db
      .select({
        id: albums.id,
        spotifyId: albums.spotifyId,
        title: albums.title,
        artist: albums.artist,
        year: albums.year,
        wikipediaUrl: albums.wikipediaUrl,
        appleMusicUrl: albums.appleMusicUrl,
        durationMs: albums.durationMs,
        rating: ratings.rating,
        favourite: ratings.favourite,
        ratedAt: ratings.ratedAt,
      })
      .from(albums)
      .innerJoin(albumLists, eq(albumLists.albumId, albums.id))
      .innerJoin(lists, and(eq(lists.id, albumLists.listId), eq(lists.slug, slug)))
      .leftJoin(ratings, eq(ratings.albumId, albums.id))
      .orderBy(albums.id);
    return c.json(rows);
  })

  .get('/ratings', async (c) => {
    const db = drizzle(c.env.DB);
    const rows = await db.select(ratingColumns).from(ratings).innerJoin(albums, eq(albums.id, ratings.albumId)).orderBy(ratings.albumId);
    return c.json(rows);
  })

  .get('/ratings/:albumId', zValidator('param', albumIdParam, invalid), async (c) => {
    const db = drizzle(c.env.DB);
    const { albumId } = c.req.valid('param');
    const [row] = await db.select(ratingColumns).from(ratings).innerJoin(albums, eq(albums.id, ratings.albumId)).where(eq(ratings.albumId, albumId));
    if (!row) return c.json({ error: 'Not rated' }, 404);
    return c.json(row);
  })

  /** Who is signed in, if anyone, and whether they can rate. loginUrl is null until Access is set up. */
  .get('/me', async (c) => {
    const user = await accessUser(c);
    return c.json({
      user: user ?? null,
      canWrite: Boolean(user) || devWrites(c),
      loginUrl: accessConfigured(c) ? '/login' : null,
      logoutUrl: user ? '/cdn-cgi/access/logout' : null,
    });
  });

/** Writes, behind Cloudflare Access (/api/admin/* is an Access-protected path) and the Worker's own check. */
const admin = new Hono<AppEnv>()
  .use(requireAccess)
  /**
   * Rate an album, or change its rating or favourite flag. favourite is kept when left out.
   * rated_at moves only when the star rating changes, so favouriting doesn't count as re-rating.
   */
  .put('/ratings/:albumId', zValidator('param', albumIdParam, invalid), zValidator('json', ratingBody, invalid), async (c) => {
    const db = drizzle(c.env.DB);
    const { albumId } = c.req.valid('param');
    const body = c.req.valid('json');
    const [album] = await db.select({ id: albums.id }).from(albums).where(eq(albums.id, albumId));
    if (!album) return c.json({ error: 'No such album' }, 404);

    const now = new Date().toISOString();
    await db
      .insert(ratings)
      .values({ albumId, rating: body.rating, favourite: body.favourite ?? false, ratedAt: now })
      .onConflictDoUpdate({
        target: ratings.albumId,
        set: {
          rating: sql`excluded.rating`,
          favourite: body.favourite === undefined ? sql`${ratings.favourite}` : sql`excluded.favourite`,
          ratedAt: sql`CASE WHEN ${ratings.rating} = excluded.rating THEN ${ratings.ratedAt} ELSE excluded.rated_at END`,
        },
      });
    const [row] = await db.select(ratingColumns).from(ratings).innerJoin(albums, eq(albums.id, ratings.albumId)).where(eq(ratings.albumId, albumId));
    return c.json(row);
  })

  .delete('/ratings/:albumId', zValidator('param', albumIdParam, invalid), async (c) => {
    const db = drizzle(c.env.DB);
    const { albumId } = c.req.valid('param');
    await db.delete(ratings).where(eq(ratings.albumId, albumId));
    return c.body(null, 204);
  });


const app = new Hono<AppEnv>()
  .route('/api/admin', admin)
  .route('/api', api)
  // An Access-protected path: by the time a request gets here, Access has signed the user in.
  // Without a valid token, Access isn't covering /login, so say so instead of bouncing home silently.
  .get('/login', async (c) => {
    if (await accessUser(c)) return c.redirect('/', 302);
    return c.html(
      `<!DOCTYPE html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Sign in</title>` +
        `<body style="font:15px/1.5 system-ui,sans-serif;background:#0e0e0f;color:#f1f1f2;max-width:34rem;margin:15vh auto;padding:0 20px">` +
        `<h1 style="font-size:20px">Sign-in isn't set up</h1>` +
        `<p>This page should be protected by Cloudflare Access, but the request reached the site without an Access sign-in. ` +
        `Check that the Access application includes <code>${new URL(c.req.url).host}/login</code> and that its AUD tag matches the site's settings.</p>` +
        `<p><a style="color:inherit" href="/">Back to the albums</a></p>`,
      503,
    );
  })
  .all('/api/*', (c) => c.json({ error: 'Not found' }, 404))
  // Only /api/* and /login reach the Worker (run_worker_first); this is a fallback for anything else.
  .all('*', (c) => c.env.ASSETS.fetch(c.req.raw));

app.onError((err, c) => {
  if (err instanceof HTTPException) {
    const res = err.getResponse();
    return err.res ? res : c.json({ error: err.message }, err.status);
  }
  console.error(err);
  return c.json({ error: 'Internal error' }, 500);
});

export type Api = typeof api;
export type AdminApi = typeof admin;
export default app;
