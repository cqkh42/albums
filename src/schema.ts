import { sql } from 'drizzle-orm';
import { check, index, integer, primaryKey, real, sqliteTable, text, uniqueIndex } from 'drizzle-orm/sqlite-core';

/** A cover image at one size. Covers live on Spotify's CDN for now; only the URLs are stored. */
export type Cover = { url: string; width: number; height: number };

/** Every album we know about, from any list. The id is ours, so an album needs no Spotify id. */
export const albums = sqliteTable(
  'albums',
  {
    id: integer('id').primaryKey({ autoIncrement: true }),
    spotifyId: text('spotify_id'),
    title: text('title').notNull(),
    artist: text('artist').notNull(),
    year: integer('year'),
    genres: text('genres', { mode: 'json' }).$type<string[]>().notNull().default(sql`'[]'`),
    styles: text('styles', { mode: 'json' }).$type<string[]>().notNull().default(sql`'[]'`),
    covers: text('covers', { mode: 'json' }).$type<Cover[]>().notNull().default(sql`'[]'`),
    // Scraped from the album's 1001 page by the weekly sync; NULL until found.
    wikipediaUrl: text('wikipedia_url'),
    appleMusicUrl: text('apple_music_url'),
    // Total running time, summed from the album's tracks on Spotify by the weekly sync; NULL until known.
    durationMs: integer('duration_ms'),
  },
  (t) => [
    // SQLite treats NULLs as distinct, so many albums can lack a Spotify id.
    uniqueIndex('albums_spotify_id_unique').on(t.spotifyId),
    check('albums_title_not_blank', sql`length(trim(${t.title})) > 0`),
    check('albums_artist_not_blank', sql`length(trim(${t.artist})) > 0`),
    check('albums_year_range', sql`${t.year} IS NULL OR ${t.year} BETWEEN 1900 AND 2100`),
    check('albums_genres_json', sql`json_valid(${t.genres}) AND json_type(${t.genres}) = 'array'`),
    check('albums_styles_json', sql`json_valid(${t.styles}) AND json_type(${t.styles}) = 'array'`),
    check('albums_covers_json', sql`json_valid(${t.covers}) AND json_type(${t.covers}) = 'array'`),
    check('albums_wikipedia_url', sql`${t.wikipediaUrl} IS NULL OR ${t.wikipediaUrl} LIKE 'https://%.wikipedia.org/wiki/%'`),
    check('albums_duration_ms', sql`${t.durationMs} IS NULL OR ${t.durationMs} > 0`),
    check('albums_apple_music_url', sql`${t.appleMusicUrl} IS NULL OR ${t.appleMusicUrl} LIKE 'https://music.apple.com/%'`),
  ],
);

/** A curated list of albums. Only 1001albums for now. */
export const lists = sqliteTable(
  'lists',
  {
    id: integer('id').primaryKey({ autoIncrement: true }),
    slug: text('slug').notNull(),
    name: text('name').notNull(),
    url: text('url'),
  },
  (t) => [
    uniqueIndex('lists_slug_unique').on(t.slug),
    check('lists_slug_format', sql`${t.slug} GLOB '[a-z0-9]*' AND ${t.slug} NOT GLOB '*[^a-z0-9-]*'`),
  ],
);

/**
 * Which albums are on which list, with what that list's source says about them.
 * The 1001 stats (votes, average rating, controversy) belong to the list, not the album.
 */
export const albumLists = sqliteTable(
  'album_lists',
  {
    albumId: integer('album_id').notNull().references(() => albums.id, { onDelete: 'cascade' }),
    listId: integer('list_id').notNull().references(() => lists.id, { onDelete: 'cascade' }),
    externalId: text('external_id'),
    url: text('url'),
    votes: integer('votes'),
    averageRating: real('average_rating'),
    controversialScore: real('controversial_score'),
  },
  (t) => [
    primaryKey({ columns: [t.albumId, t.listId] }),
    index('album_lists_list_id_idx').on(t.listId),
    uniqueIndex('album_lists_external_id_unique').on(t.listId, t.externalId),
    check('album_lists_votes_nonneg', sql`${t.votes} IS NULL OR ${t.votes} >= 0`),
    check('album_lists_average_rating_range', sql`${t.averageRating} IS NULL OR ${t.averageRating} BETWEEN 0 AND 5`),
  ],
);

/**
 * Jack's rating and favourite flag: at most one row per album. Either can be set without the other: a row
 * holds stars (1 to 5, with the time they were set), a favourite, or both, never neither.
 */
export const ratings = sqliteTable(
  'ratings',
  {
    // RESTRICT: a rating is never deleted as a side effect of deleting or rebuilding its album.
    albumId: integer('album_id').primaryKey().references(() => albums.id, { onDelete: 'restrict' }),
    // NULL when the album is a favourite but has no stars.
    rating: integer('rating'),
    favourite: integer('favourite', { mode: 'boolean' }).notNull().default(false),
    // When the stars were last changed; NULL exactly when rating is.
    ratedAt: text('rated_at'),
  },
  (t) => [
    check('ratings_rating_range', sql`${t.rating} IS NULL OR ${t.rating} BETWEEN 1 AND 5`),
    check('ratings_favourite_bool', sql`${t.favourite} IN (0, 1)`),
    check('ratings_rated_at_iso', sql`${t.ratedAt} IS NULL OR ${t.ratedAt} GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T*Z'`),
    check('ratings_rated_at_with_rating', sql`(${t.rating} IS NULL) = (${t.ratedAt} IS NULL)`),
    check('ratings_not_empty', sql`${t.rating} IS NOT NULL OR ${t.favourite} = 1`),
  ],
);

/**
 * Albums whose 1001 rating the weekly sync has already copied in. The sync imports a 1001 rating only once,
 * so a rating cleared on the site stays cleared.
 */
export const ratingImports = sqliteTable('rating_imports', {
  albumId: integer('album_id').primaryKey().references(() => albums.id, { onDelete: 'cascade' }),
  importedAt: text('imported_at').notNull().default(sql`(strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))`),
});
