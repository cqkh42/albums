// What the API sends. The Worker, the page (site/client) and the browser tests (e2e) all use these, so a
// change that one of them hasn't caught up with fails the typecheck.
import type { Cover } from './schema';

/** An album's rating as sent. Nulls mean no stars; favourite is null too where an album has no ratings row. */
export interface RatingRow { rating: number | null; favourite: boolean | null; ratedAt: string | null }

/** One of the albums in GET /api/albums. */
export interface AlbumRow extends RatingRow {
  id: number;
  spotifyId: string | null;
  title: string;
  artist: string;
  year: number | null;
  covers: Cover[];
  /** Its page on 1001albumsgenerator.com. */
  url: string | null;
  wikipediaUrl: string | null;
  durationMs: number | null;
}

/** GET /api/me. */
export interface Me { user: string | null; canWrite: boolean; loginUrl: string | null }

/** How long the edge keeps /api/albums, in seconds. A write clears it in the writer's data centre at once. */
export const ALBUMS_EDGE_TTL = 60;
