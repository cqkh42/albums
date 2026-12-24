// Ratings: what each tile holds, the badge on it, saving changes to the Worker, and the shared
// state the card draws from. A tile's rating lives in its data-* attributes, so sorting and the
// Show filter can read it straight off the grid.
import { batch, signal } from '@preact/signals';
import { icon, el } from './util';

export interface Rating { rating: number; favourite: boolean; ratedAt: string | null }

/** The tile whose card is open, or null. */
export const current = signal<HTMLLIElement | null>(null);
/** 'loading' until the albums arrive, then 'ok' or 'failed'. */
export const api = signal<'loading' | 'ok' | 'failed'>('loading');
/** Whether this visitor can rate (signed in through Cloudflare Access). */
export const canWrite = signal(false);
/** Where to sign in, or null until /api/me has said (or if sign-in isn't set up). */
export const loginUrl = signal<string | null>(null);
/** The sign-in link that comes back to `view`, a path on this site. */
export const signInTo = (view: string) => `${loginUrl.value}?to=${encodeURIComponent(view)}`;
/** Bumped whenever any tile's rating changes, so the card redraws. */
export const version = signal(0);
/** The line under the stars: "Saved", or why a save failed. */
export const note = signal<{ text: string; kind?: 'ok' | 'err'; fading?: boolean; signIn?: boolean }>({ text: '' });

let noteTimer = 0;
export function say(text: string, kind?: 'ok' | 'err', signIn = false) {
  clearTimeout(noteTimer);
  note.value = { text, kind, signIn };
  // A quiet "Saved" that fades away on its own.
  if (kind === 'ok') {
    noteTimer = window.setTimeout(() => {
      note.value = { text, kind, fading: true };
      noteTimer = window.setTimeout(() => { if (note.value.text === text) say(''); }, 400);
    }, 1400);
  }
}

export const readLocal = (li: HTMLElement): Rating => ({
  rating: +(li.dataset.rating || 0),
  favourite: !!li.dataset.fav,
  ratedAt: li.dataset.ratedAt || null,
});

/** Store a rating on its tile. The stars and the favourite flag are independent: either can be set alone. */
export function setLocal(li: HTMLElement, r: Partial<Rating> | null) {
  const rating = Number.isInteger(r?.rating) && (r?.rating as number) >= 1 && (r?.rating as number) <= 5 ? (r?.rating as number) : 0;
  if (rating) {
    li.dataset.rating = String(rating);
    if (typeof r?.ratedAt === 'string') li.dataset.ratedAt = r.ratedAt; else delete li.dataset.ratedAt;
  } else {
    delete li.dataset.rating; delete li.dataset.ratedAt;
  }
  if (r?.favourite) li.dataset.fav = '1'; else delete li.dataset.fav;
  paint(li);
  version.value++;
}

// The badge in the corner of a rated or favourite tile.
function paint(li: HTMLElement) {
  li.querySelector('.badge')?.remove();
  const r = readLocal(li);
  if (!r.rating && !r.favourite) return;
  const seen = el('span', {}, !!r.rating && icon('star', 11, 'star'), !!r.rating && String(r.rating), r.favourite && icon('heart', 11, 'fav'));
  seen.setAttribute('aria-hidden', 'true');
  const said = el('span', { className: 'sr', textContent: r.rating ? `Rated ${r.rating} of 5${r.favourite ? ', a favourite' : ''}` : 'A favourite' });
  li.append(el('span', { className: 'badge' }, seen, said));
}

/* ---------- Saving ---------- */

// Each album saves one request at a time, so the server sees changes in the order they were made.
// A change made while a request is out is sent when it returns. The screen shows the latest
// change; if a save fails and nothing newer has been asked for, it goes back to what the server
// last confirmed.
interface Saves { confirmed: Rating; seq: number; busy: boolean; endedAt: number }
const saves = new Map<string, Saves>();
let afterChange = () => {};
/** What to run when any rating changes (the grid refilters and moves its divider). */
export const onChange = (fn: () => void) => { afterChange = fn; };

export function change(li: HTMLElement, next: Rating | null) {
  const id = li.dataset.id;
  if (!id) return;
  let s = saves.get(id);
  if (!s) {
    s = { confirmed: readLocal(li), seq: 0, busy: false, endedAt: 0 };
    saves.set(id, s);
  }
  s.seq++;
  batch(() => {
    setLocal(li, next);
    if (li === current.value) say('');
  });
  afterChange();
  flush(li, s);
}

/** Whether any change is still on its way to the server. */
export const saving = () => [...saves.values()].some(s => s.busy);

/**
 * Take in ratings fetched again from the server, which may be as old as `asOf`. An album being saved, or
 * saved since then, keeps what it has: the fetched copy could predate the save.
 */
export function refresh(fetched: Iterable<[HTMLElement, Rating]>, asOf: number) {
  let changed = false;
  batch(() => {
    for (const [li, r] of fetched) {
      const s = saves.get(li.dataset.id || '');
      if (s && (s.busy || s.endedAt >= asOf)) continue;
      if (s) s.confirmed = r;
      const have = readLocal(li);
      if (have.rating === r.rating && have.favourite === r.favourite && have.ratedAt === r.ratedAt) continue;
      setLocal(li, r);
      changed = true;
    }
  });
  if (changed) afterChange();
}

type Request = { method: 'DELETE' } | { method: 'PUT'; body: Partial<Pick<Rating, 'rating' | 'favourite'>> };

// The next request to move the server from `have` to `want`, or null if they already agree. Clearing the
// stars is a DELETE of its own (it keeps the favourite flag), so a change can take two requests.
function request(want: Rating, have: Rating): Request | null {
  if (!want.rating && have.rating) return { method: 'DELETE' };
  const body: Partial<Rating> = {};
  if (want.rating && want.rating !== have.rating) body.rating = want.rating;
  if (want.favourite !== have.favourite) body.favourite = want.favourite;
  return Object.keys(body).length ? { method: 'PUT', body } : null;
}

class SaveError extends Error {}
class SignedOut extends SaveError {}
async function send(id: string, req: Request, have: Rating): Promise<Rating> {
  const body = req.method === 'PUT' ? req.body : null;
  const res = await fetch(`/api/admin/ratings/${encodeURIComponent(id)}`, {
    method: req.method,
    headers: body ? { 'content-type': 'application/json', accept: 'application/json' } : { accept: 'application/json' },
    body: body ? JSON.stringify(body) : undefined,
    // An expired Access session answers with a redirect to the sign-in page; don't follow it.
    redirect: 'manual',
  });
  if (res.type === 'opaqueredirect' || res.status === 401 || res.status === 403) {
    throw new SignedOut('Your sign-in has expired.');
  }
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}));
    throw new SaveError(typeof detail.error === 'string' ? detail.error : res.statusText || `HTTP ${res.status}`);
  }
  if (req.method === 'DELETE') return { ...have, rating: 0, ratedAt: null };
  const r = await res.json();
  return { rating: r.rating ?? 0, favourite: !!r.favourite, ratedAt: r.ratedAt ?? null };
}

async function flush(li: HTMLElement, s: Saves) {
  if (s.busy) return;
  s.busy = true;
  let error: unknown = null;
  const id = li.dataset.id as string;
  // Send until the server agrees with the screen. Clearing the stars and the favourite together takes two
  // requests; past that, rounds with no newer change mean the server won't agree, so stop.
  for (let quiet = 0; quiet < 2; ) {
    const req = request(readLocal(li), s.confirmed);
    if (!req) break;
    const seq = s.seq;
    try {
      s.confirmed = await send(id, req, s.confirmed);
    } catch (err) {
      console.warn('Could not save the rating', err);
      if (s.seq === seq) { error = err; break; } // nothing newer: give up and revert
      // Otherwise send the newer change.
    }
    quiet = s.seq === seq ? quiet + 1 : 0;
  }
  s.busy = false;
  s.endedAt = Date.now();
  // Show what the server holds: its timestamps on success, the last confirmed value on failure.
  setLocal(li, s.confirmed);
  afterChange();
  if (li !== current.value) return;
  if (error) {
    say(error instanceof SaveError ? `Couldn't save. ${error.message.replace(/\.?$/, '.')}`
      : "Couldn't save. Check your connection and try again.", 'err', error instanceof SignedOut);
  } else say('Saved', 'ok');
}
