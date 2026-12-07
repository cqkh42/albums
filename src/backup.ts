import { eq } from 'drizzle-orm';
import { drizzle } from 'drizzle-orm/d1';
import type { Bindings } from './env';
import { albums, ratings } from './schema';

/**
 * Copies every rating to R2 as ratings/YYYY-MM-DD.json, run daily by the cron trigger in wrangler.jsonc.
 * Each row carries the album's Spotify id, title and artist, so a backup can be restored on its own.
 * D1 Time Travel also keeps point-in-time history (30 days on the paid plan, 7 on free).
 */
export async function backupRatings(env: Bindings, now = new Date()): Promise<string> {
  const rows = await drizzle(env.DB)
    .select({
      albumId: ratings.albumId,
      spotifyId: albums.spotifyId,
      title: albums.title,
      artist: albums.artist,
      rating: ratings.rating,
      favourite: ratings.favourite,
      ratedAt: ratings.ratedAt,
    })
    .from(ratings)
    .innerJoin(albums, eq(albums.id, ratings.albumId))
    .orderBy(ratings.albumId);
  const key = `ratings/${now.toISOString().slice(0, 10)}.json`;
  await env.BACKUPS.put(key, JSON.stringify({ takenAt: now.toISOString(), ratings: rows }, null, 1), {
    httpMetadata: { contentType: 'application/json' },
  });
  console.log(`Backed up ${rows.length} ratings to ${key}`);
  return key;
}
