// Ratings: changing an album's, saving it to the Worker, and the shared state the card draws from.
import { batch, signal } from '@preact/signals';
import { type Album, type Rating, toRating } from './albums';

/** The album whose card is open, or null. */
export const current = signal<Album | null>(null);
/** Whether this visitor can rate (signed in through Cloudflare Access). */
export const canWrite = signal(false);
/** Where to sign in, or null until /api/me has said (or if sign-in isn't set up). */
export const loginUrl = signal<string | null>(null);
/** The sign-in link that comes back to `view`, a path on this site. */
export const signInTo = (view: string) => `${loginUrl.value}?to=${encodeURIComponent(view)}`;
/** The albums whose ratings changed in the latest change. A new list each time, so reading it redraws. */
export const changed = signal<readonly Album[]>([]);

/* ---------- Messages ---------- */

/** The quiet "Saved" under the stars, which fades away on its own. */
export const savedNote = signal<'shown' | 'fading' | null>(null);
/** Changes that couldn't be saved, until they've been seen: in the card, or as a toast when none is open. */
export const failures = signal<readonly { album: Album; reason: string; signIn: boolean }[]>([]);

let noteTimer = 0;
function hideSaved() {
  clearTimeout(noteTimer);
  savedNote.value = null;
}
function showSaved() {
  hideSaved();
  savedNote.value = 'shown';
  noteTimer = window.setTimeout(() => {
    savedNote.value = 'fading';
    noteTimer = window.setTimeout(hideSaved, 400);
  }, 1400);
}
export function clearMessages() {
  hideSaved();
  failures.value = [];
}
const forget = (a: Album) => { if (failures.value.some(f => f.album === a)) failures.value = failures.value.filter(f => f.album !== a); };

/* ---------- Ratings ---------- */

/** A copy of an album's rating. */
export const ratingOf = ({ rating, favourite, ratedAt }: Album): Rating => ({ rating, favourite, ratedAt });

/** Set ratings here, without saving them. The stars and the favourite flag are independent: either can be set alone. */
function setLocal(ratings: (readonly [Album, Rating])[]) {
  for (const [a, r] of ratings) Object.assign(a, r);
  changed.value = ratings.map(([a]) => a);
}

/* ---------- Saving ---------- */

// Each album saves one request at a time, so the server sees changes in the order they were made.
// A change made while a request is out is sent when it returns. The screen shows the latest
// change; if a save fails and nothing newer has been asked for, it goes back to what the server
// last confirmed.
interface Saves { confirmed: Rating; seq: number; busy: boolean; endedAt: number }
const saves = new Map<number, Saves>();

export function change(a: Album, next: Rating) {
  let s = saves.get(a.id);
  if (!s) {
    s = { confirmed: ratingOf(a), seq: 0, busy: false, endedAt: 0 };
    saves.set(a.id, s);
  }
  s.seq++;
  batch(() => {
    setLocal([[a, next]]);
    forget(a); // it's being tried again
    if (a === current.value) hideSaved();
  });
  flush(a, s);
}

/** Whether any change is still on its way to the server. */
export const saving = () => [...saves.values()].some(s => s.busy);

/**
 * Take in ratings fetched again from the server, which may be as old as `asOf`. An album being saved, or
 * saved since then, keeps what it has: the fetched copy could predate the save.
 */
export function refresh(fetched: Iterable<readonly [Album, Rating]>, asOf: number) {
  const news: (readonly [Album, Rating])[] = [];
  for (const [a, r] of fetched) {
    const s = saves.get(a.id);
    if (s && (s.busy || s.endedAt >= asOf)) continue;
    if (s) s.confirmed = r;
    if (a.rating !== r.rating || a.favourite !== r.favourite || a.ratedAt !== r.ratedAt) news.push([a, r]);
  }
  if (news.length) setLocal(news);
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
async function send(id: number, req: Request, have: Rating): Promise<Rating> {
  const body = req.method === 'PUT' ? req.body : null;
  const res = await fetch(`/api/admin/ratings/${id}`, {
    method: req.method,
    headers: body ? { 'content-type': 'application/json', accept: 'application/json' } : { accept: 'application/json' },
    body: body ? JSON.stringify(body) : undefined,
    // An expired Access session answers with a redirect to the sign-in page; don't follow it.
    redirect: 'manual',
    // Let it finish if the app is closed straight after a tap.
    keepalive: true,
  });
  if (res.type === 'opaqueredirect' || res.status === 401 || res.status === 403) {
    throw new SignedOut('Your sign-in has expired.');
  }
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}));
    throw new SaveError(typeof detail.error === 'string' ? detail.error : res.statusText || `HTTP ${res.status}`);
  }
  if (req.method === 'DELETE') return { ...have, rating: 0, ratedAt: null };
  return toRating(await res.json());
}

async function flush(a: Album, s: Saves) {
  if (s.busy) return;
  s.busy = true;
  let error: unknown = null;
  // Send until the server agrees with the screen. Clearing the stars and the favourite together takes two
  // requests; past that, rounds with no newer change mean the server won't agree, so stop.
  for (let quiet = 0; quiet < 2; ) {
    const req = request(ratingOf(a), s.confirmed);
    if (!req) break;
    const seq = s.seq;
    try {
      s.confirmed = await send(a.id, req, s.confirmed);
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
  setLocal([[a, s.confirmed]]);
  if (error) {
    const reason = error instanceof SaveError ? error.message.replace(/\.?$/, '.') : 'Check your connection and try again.';
    failures.value = [...failures.value, { album: a, reason, signIn: error instanceof SignedOut }];
  } else if (a === current.value) showSaved();
}
