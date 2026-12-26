// The albums as the page holds them: fetched from the Worker's /api/albums (which reads D1) and kept as a
// plain list. Nothing here touches the page.
import type { AlbumRow, RatingRow } from '../../src/api';
import { safeUrl, WIKI } from './util';

/** A rating as the page holds it: 0 for no stars. */
export interface Rating { rating: number; favourite: boolean; ratedAt: string | null }

/** An album. Its rating changes as it's rated: see ratings.ts. Its covers are smallest first. */
export interface Album extends Omit<AlbumRow, keyof RatingRow>, Rating {}

const COVERS = ['i.scdn.co', 'upload.wikimedia.org', '*.mzstatic.com'];
const PAGES = ['1001albumsgenerator.com'];

export const toRating = ({ rating, favourite, ratedAt }: RatingRow): Rating => ({ rating: rating ?? 0, favourite: !!favourite, ratedAt });

/** The API's albums, keeping only links to sites we expect. */
export const toAlbums = (rows: AlbumRow[]): Album[] => rows.map(a => ({
  ...a,
  covers: a.covers.filter(c => safeUrl(c.url, COVERS)).sort((x, y) => x.width - y.width),
  url: safeUrl(a.url, PAGES),
  wikipediaUrl: safeUrl(a.wikipediaUrl, WIKI),
  ...toRating(a),
}));

export async function getJson<T>(u: string): Promise<T> {
  const r = await fetch(u, { headers: { accept: 'application/json' } });
  if (!r.ok) throw new Error(`${u}: HTTP ${r.status}`);
  return r.json();
}

export async function fetchRows() {
  const got = await getJson<AlbumRow[]>('/api/albums');
  if (!Array.isArray(got)) throw new Error('/api/albums: not a list');
  return got;
}
