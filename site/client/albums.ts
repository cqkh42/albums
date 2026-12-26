// The albums as the page holds them: fetched from the Worker's /api/albums (which reads D1), checked, and
// kept as a plain list. Nothing here touches the page.
import { safeUrl, WIKI } from './util';

export interface Rating { rating: number; favourite: boolean; ratedAt: string | null }

/** An album. Its rating (0 for none) changes as it's rated: see ratings.ts. */
export interface Album extends Rating {
  id: number | null;
  /** A readable, stable id for its #album/<slug> link. */
  slug: string;
  spotifyId: string | null;
  title: string;
  artist: string;
  year: number | null;
  /** Smallest first. */
  covers: { url: string; width: number }[];
  /** Its page on 1001albumsgenerator.com. */
  url: string | null;
  wikipediaUrl: string | null;
  durationMs: number | null;
}

/** An album as the API sends it. */
export interface Row {
  id?: number;
  spotifyId?: string | null;
  title: string;
  artist: string;
  year?: number | null;
  covers?: { url: string; width: number }[];
  url?: string | null;
  wikipediaUrl?: string | null;
  durationMs?: number | null;
  rating?: number | null;
  favourite?: boolean;
  ratedAt?: string | null;
}

const COVERS = ['i.scdn.co', 'upload.wikimedia.org', '*.mzstatic.com'];
const PAGES = ['1001albumsgenerator.com'];

/** A rating with only values we expect: 1 to 5 stars or none, and a time only when there are stars. */
export function tidyRating(r: { rating?: number | null; favourite?: boolean; ratedAt?: string | null } | null): Rating {
  const n = r?.rating ?? 0;
  const rating = Number.isInteger(n) && n >= 1 && n <= 5 ? n : 0;
  return { rating, favourite: !!r?.favourite, ratedAt: rating && typeof r?.ratedAt === 'string' ? r.ratedAt : null };
}

const slugify = (s: unknown) => String(s || '').normalize('NFKD').replace(/[\u0080-\uffff]/g, '').toLowerCase()
  .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');

// The 1001 slug ("rumours", the end of its 1001 page URL), with the artist added where two albums share one
// ("third-portishead").
function slugs(rows: Row[]) {
  const base = rows.map(a => slugify((a.url || '').split('/').pop() || a.title) || slugify(a.spotifyId));
  const counts = new Map<string, number>();
  for (const b of base) counts.set(b, (counts.get(b) || 0) + 1);
  const seen = new Set<string>();
  return rows.map((a, i) => {
    let s = counts.get(base[i]) === 1 ? base[i] : `${base[i]}-${slugify(a.artist)}`.replace(/^-+|-+$/g, '');
    if (seen.has(s)) s = slugify(a.spotifyId) || `${s}-${seen.size}`; // same title, same artist
    seen.add(s);
    return s;
  });
}

export function toAlbums(rows: Row[]): Album[] {
  const names = slugs(rows);
  return rows.map((a, i) => ({
    id: Number.isInteger(a.id) ? (a.id as number) : null,
    slug: names[i],
    spotifyId: /^[A-Za-z0-9]+$/.test(a.spotifyId || '') ? (a.spotifyId as string) : null,
    title: a.title,
    artist: a.artist,
    year: Number.isInteger(a.year) ? (a.year as number) : null,
    covers: (Array.isArray(a.covers) ? a.covers : [])
      .filter(c => c && Number.isInteger(c.width) && safeUrl(c.url, COVERS))
      .sort((x, y) => x.width - y.width),
    url: safeUrl(a.url, PAGES),
    wikipediaUrl: safeUrl(a.wikipediaUrl, WIKI),
    durationMs: Number.isFinite(a.durationMs) && (a.durationMs as number) > 0 ? (a.durationMs as number) : null,
    ...tidyRating(a),
  }));
}

export async function getJson<T>(u: string): Promise<T> {
  const r = await fetch(u, { headers: { accept: 'application/json' } });
  if (!r.ok) throw new Error(`${u}: HTTP ${r.status}`);
  return r.json();
}

export async function fetchRows() {
  const got = await getJson<unknown>('/api/albums');
  if (!Array.isArray(got)) throw new Error('/api/albums: not a list');
  return got.filter((a): a is Row => a && typeof a.title === 'string' && typeof a.artist === 'string');
}
