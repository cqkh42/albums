// The album grid: draw the tiles from the Worker's /api/albums (which reads D1), shuffle and sort them,
// search, zoom, keyboard moves, the URL, and opening and closing the album card (whose contents are the
// Preact component in Card.tsx).
import { batch } from '@preact/signals';
import { h, render as draw } from 'preact';
import { Card } from './Card';
import { api, canWrite, current, loginUrl, onChange, type Rating, refresh, say, saving, setLocal, signInTo } from './ratings';
import { $, el, icon, plain, safeUrl, store, WIKI } from './util';

interface Album {
  id?: number;
  spotifyId?: string;
  title: string;
  artist: string;
  year?: number;
  covers?: { url: string; width: number }[];
  url?: string;
  wikipediaUrl?: string;
  durationMs?: number;
  rating?: number | null;
  favourite?: boolean;
  ratedAt?: string | null;
}
interface Me { canWrite?: boolean; loginUrl?: string }

const grid = $<HTMLUListElement>('#grid');
const bleed = $('#bleed');
const sort = $<HTMLSelectElement>('#sort');
const order = $('#order');
const zoom = $<HTMLInputElement>('#zoom');
const search = $<HTMLInputElement>('#q');
const filter = $<HTMLSelectElement>('#filter');
const header = $('header');
const empty = $('#empty');
const dialog = $<HTMLDialogElement>('#card');
const link = (li: Element) => li.firstElementChild as HTMLAnchorElement;
const baseTitle = document.title;

const collator = new Intl.Collator(undefined, { sensitivity: 'base', numeric: true });
// Ignore leading punctuation ("...And Justice For All") and, for artists, a leading "The ".
// Remembered, because a sort asks for each one many times over and they never change.
const keys: Record<string, Map<HTMLElement, string>> = {};
const key = (li: HTMLElement, k: string) => {
  keys[k] ??= new Map();
  let v = keys[k].get(li);
  if (v === undefined) {
    v = (li.dataset[k] || '').replace(/^[^\p{L}\p{N}]+/u, '');
    if (k === 'artist') v = v.replace(/^the\s+/i, '');
    keys[k].set(li, v);
  }
  return v;
};

/* ---------- Tiles ---------- */

// How long the Worker's edge cache may hold /api/albums (ALBUMS_EDGE_TTL in src/index.ts).
const EDGE_TTL = 60_000;
const ratingOf = (a: Album): Rating => ({ rating: a.rating ?? 0, favourite: !!a.favourite, ratedAt: a.ratedAt ?? null });

const COVERS = ['i.scdn.co', 'upload.wikimedia.org', '*.mzstatic.com'];
const PAGES = ['1001albumsgenerator.com'];
async function getJson<T>(u: string): Promise<T> {
  const r = await fetch(u, { headers: { accept: 'application/json' } });
  if (!r.ok) throw new Error(`${u}: HTTP ${r.status}`);
  return r.json();
}
const slugify = (s: unknown) => String(s || '').normalize('NFKD').replace(/[\u0080-￿]/g, '').toLowerCase()
  .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');

// A readable, stable id for each album's #album/<slug> link: the 1001 slug ("rumours", the end of its 1001
// page URL), with the artist added where two albums share one ("third-portishead").
function slugs(albums: Album[]) {
  const base = albums.map(a => slugify((a.url || '').split('/').pop() || a.title) || slugify(a.spotifyId));
  const counts = new Map<string, number>();
  for (const b of base) counts.set(b, (counts.get(b) || 0) + 1);
  const seen = new Set<string>();
  return albums.map((a, i) => {
    let s = counts.get(base[i]) === 1 ? base[i] : `${base[i]}-${slugify(a.artist)}`.replace(/^-+|-+$/g, '');
    if (seen.has(s)) s = slugify(a.spotifyId) || `${s}-${seen.size}`; // same title, same artist
    seen.add(s);
    return s;
  });
}

const missing = (name: string, artist: string) =>
  el('span', { className: 'missing' }, el('span', { textContent: name }), el('span', { textContent: artist }));

function tile(a: Album, slug: string) {
  const year = Number.isInteger(a.year) ? String(a.year) : '';
  const label = `${a.title} by ${a.artist}${year ? ` (${year})` : ''}`;
  const images = (Array.isArray(a.covers) ? a.covers : [])
    .filter(i => i && Number.isInteger(i.width) && safeUrl(i.url, COVERS))
    .sort((x, y) => x.width - y.width);
  let img: HTMLElement;
  if (images.length) {
    // Default to the ~300px cover; srcset lets the browser drop to 64px or step up to 640px. sizes="auto" sizes
    // the download to the tile's real width at the current zoom (Chromium); others fall back to 150px.
    img = el('img', {
      loading: 'lazy', decoding: 'async', width: 300, height: 300, alt: label, sizes: 'auto, 150px',
      srcset: images.map(i => `${i.url} ${i.width}w`).join(', '),
      src: (images.find(i => i.width >= 250) || images[images.length - 1]).url,
    });
  } else {
    img = missing(a.title, a.artist);
  }
  const li = el('li', {}, el('a', { href: safeUrl(a.url, PAGES) || '#', title: label, tabIndex: -1 }, img));
  Object.assign(li.dataset, {
    spotify: /^[A-Za-z0-9]+$/.test(a.spotifyId || '') ? a.spotifyId : '', slug, artist: a.artist, name: a.title, year,
  });
  if (Number.isInteger(a.id)) li.dataset.id = String(a.id);
  const w = safeUrl(a.wikipediaUrl, WIKI);
  if (w) li.dataset.wiki = w; // the card's Wikipedia button uses it
  if (Number.isFinite(a.durationMs) && (a.durationMs as number) > 0) li.dataset.duration = String(a.durationMs);
  return li;
}

async function getAlbums() {
  const got = await getJson<unknown>('/api/albums');
  if (!Array.isArray(got)) throw new Error('/api/albums: not a list');
  return got.filter((a): a is Album => a && typeof a.title === 'string' && typeof a.artist === 'string');
}

async function start() {
  let loadedAt = Date.now();
  let albums: Album[];
  try {
    albums = location.protocol === 'file:' ? [] : await getAlbums();
  } catch (err) {
    console.error('The albums could not be loaded.', err);
    api.value = 'failed';
    // A home screen app has no reload button, so offer one.
    const again = el('button', { type: 'button', className: 'text-text underline', textContent: 'Try again' });
    again.addEventListener('click', () => { again.disabled = true; start(); });
    empty.replaceChildren("The albums couldn't be loaded just now. ", again);
    empty.hidden = false;
    return;
  }
  empty.textContent = 'No matches';
  const names = slugs(albums);
  const tiles = albums.map((a, i) => tile(a, names[i]));
  grid.append(...tiles);

  /* ---------- Covers ---------- */

  // Fade covers in as they arrive. "load" doesn't bubble, so listen in the capture phase.
  function failed(img: HTMLImageElement) {
    const li = img.closest('li');
    if (!li || li.classList.contains('failed')) return;
    li.classList.add('failed');
    link(li).append(missing(li.dataset.name || '', li.dataset.artist || ''));
  }
  const isImg = (t: EventTarget | null): t is HTMLImageElement => t instanceof HTMLImageElement;
  grid.addEventListener('load', e => { if (isImg(e.target)) e.target.classList.add('in'); }, true);
  grid.addEventListener('error', e => { if (isImg(e.target)) failed(e.target); }, true);
  for (const img of grid.querySelectorAll('img')) {
    if (img.complete) img.naturalWidth ? img.classList.add('in') : img.currentSrc && failed(img);
  }

  // On a phone the first row starts below the status bar. Fill the space above it with that row's
  // covers, mirrored (by the CSS), so they seem to carry on up behind the clock.
  let cols = 1;
  let bleedFrame = 0;
  let bleeding = '';
  function drawBleed() {
    cancelAnimationFrame(bleedFrame);
    bleedFrame = requestAnimationFrame(() => {
      if (!bleed.offsetHeight) return; // no status bar to go behind
      const row: string[] = [];
      for (let li = firstTile(); li && row.length < cols; li = step(li, 1)) {
        row.push(li.querySelector('img')?.src || '');
      }
      const now = `${cols} ${row.join(' ')}`;
      if (now === bleeding) return;
      bleeding = now;
      bleed.style.gridTemplateColumns = `repeat(${cols}, minmax(0, 1fr))`;
      bleed.replaceChildren(...row.map(src => {
        if (!src) return el('span', {});
        const img = el('img', { alt: '' });
        img.addEventListener('load', () => img.classList.add('in'));
        img.src = src;
        return img;
      }));
    });
  }

  /* ---------- Sorting, the Show filter and search ---------- */

  // The order labels read naturally for each sort.
  const words: Record<string, [string, string]> = {
    artist: ['A–Z', 'Z–A'], name: ['A–Z', 'Z–A'], year: ['Oldest', 'Newest'], rating: ['Highest', 'Lowest'], length: ['Shortest', 'Longest'],
  };
  let ascending = true;
  let query: string[] = []; // search terms, already plain()
  let ratingsReady = false;

  function shuffle<T>(a: T[]) {
    for (let i = a.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [a[i], a[j]] = [a[j], a[i]];
    }
    return a;
  }

  type Cmp = (a: HTMLElement, b: HTMLElement) => number;
  function compare(k: string): Cmp {
    if (k === 'length') {
      // Albums without a known length always go last.
      const byArtist = compare('artist');
      const lengths = new Map<HTMLElement, number>(tiles.map(li => [li, +(li.dataset.duration || 0)]));
      return (a, b) => {
        const la = lengths.get(a) as number, lb = lengths.get(b) as number;
        if (la !== lb) return !la ? 1 : !lb ? -1 : ascending ? la - lb : lb - la;
        return byArtist(a, b);
      };
    }
    if (k === 'rating') {
      // Unrated albums always go last; favourites lead within each star count, and among the unrated.
      const byArtist = compare('artist');
      const score = (li: HTMLElement) => li.dataset.rating ? +li.dataset.rating * 2 + (li.dataset.fav ? 1 : 0) : li.dataset.fav ? -1 : -2;
      const scores = new Map<HTMLElement, number>(tiles.map(li => [li, score(li)]));
      return (a, b) => {
        const sa = scores.get(a) as number, sb = scores.get(b) as number;
        if (sa !== sb) return sa < 0 && sb < 0 ? sb - sa : sa < 0 ? 1 : sb < 0 ? -1 : ascending ? sb - sa : sa - sb;
        return byArtist(a, b);
      };
    }
    const fields = ({ artist: ['artist', 'year', 'name'], name: ['name', 'artist'], year: ['year', 'artist', 'name'] } as Record<string, string[]>)[k];
    return (a, b) => {
      for (const f of fields) {
        const c = collator.compare(key(a, f), key(b, f));
        if (c) return f === k && !ascending ? -c : c;
      }
      return 0;
    };
  }

  function drawOrder() {
    const k = sort.value;
    if (k === 'random') {
      const b = el('button', { type: 'button', className: 'shuffle', title: 'Shuffle again' },
        icon('shuffle', 15), el('span', { textContent: 'Shuffle' }));
      b.dataset.act = 'shuffle';
      order.replaceChildren(b);
      return;
    }
    const [a, d] = words[k];
    const button = (act: string, label: string, name: string, pressed: boolean) => {
      const b = el('button', { type: 'button', title: label }, icon(name, 14), el('span', { textContent: label }));
      b.dataset.act = act;
      b.setAttribute('aria-pressed', String(pressed));
      return b;
    };
    order.replaceChildren(button('asc', a, 'up', ascending), button('desc', d, 'down', !ascending));
  }

  // When sorted by rating, a labelled row marks where the unrated albums start. It isn't an album,
  // so it's kept out of the list's items for screen readers.
  const divider = el('li', { className: 'divider' });
  divider.setAttribute('role', 'none');
  // The tile it goes before (having set its text), or null when it isn't needed.
  function dividerSpot() {
    if (sort.value !== 'rating' || !ratingsReady) return null;
    const shown = ordered.filter(li => !li.hidden);
    const unrated = shown.filter(li => !li.dataset.rating);
    if (!unrated.length || unrated.length === shown.length) return null;
    divider.textContent = `Not rated yet · ${unrated.length}`;
    return unrated[0];
  }
  function placeDivider() {
    settle();
    divider.remove();
    const spot = dividerSpot();
    if (spot) grid.insertBefore(divider, spot);
  }

  // Putting all 1,101 tiles in a new order takes a phone long enough to feel stuck. So lay() puts in
  // the ones that fill the screen, and adds the rest a few at a time once those have been painted.
  // Anything that needs the whole grid calls settle() first, which adds whatever is left at once.
  let ordered = tiles; // in grid order, unlike tiles, which is in page order
  let waiting: HTMLElement[] = [];
  let layFrame = 0;
  let layTimer = 0;
  function settle() {
    cancelAnimationFrame(layFrame);
    clearTimeout(layTimer);
    if (waiting.length) grid.append(...waiting);
    waiting = [];
  }
  function lay(nodes: HTMLElement[]) {
    cancelAnimationFrame(layFrame);
    clearTimeout(layTimer);
    // Two screens' worth, not counting hidden tiles.
    let room = cols * (Math.ceil((2 * window.innerHeight * cols) / width()) + 1);
    let n = 0;
    while (n < nodes.length && room > 0) if (!nodes[n++].hidden) room--;
    grid.replaceChildren(...nodes.slice(0, n));
    waiting = nodes.slice(n);
    // A frame callback runs before that frame is painted, so do the work just after it.
    const later = () => {
      layFrame = requestAnimationFrame(() => {
        layTimer = window.setTimeout(() => {
          grid.append(...waiting.splice(0, 100));
          if (waiting.length) later();
        });
      });
    };
    if (waiting.length) later();
  }

  const hay = new Map<HTMLElement, string>();
  const haystack = (li: HTMLElement) => {
    let s = hay.get(li);
    if (s === undefined) {
      s = plain(`${li.dataset.name} ${li.dataset.artist}`);
      hay.set(li, s);
    }
    return s;
  };
  function shows(li: HTMLElement) {
    const f = ratingsReady ? filter.value : 'all';
    if (f === 'rated' && !li.dataset.rating) return false;
    if (f === 'unrated' && li.dataset.rating) return false;
    if (f === 'favourite' && !li.dataset.fav) return false;
    return !query.length || query.every(t => haystack(li).includes(t));
  }

  // Hide what the Show filter and search leave out.
  function hideTiles() {
    let any = false;
    for (const li of tiles) {
      const hide = !shows(li);
      if (li.hidden !== hide) li.hidden = hide;
      any ||= !hide;
    }
    empty.hidden = any;
  }

  // Refilter the grid as it stands, then fix up the divider and the grid's tab stop.
  function applyVisibility() {
    hideTiles();
    placeDivider();
    drawBleed();
    if (!rove || rove.hidden) setRove(firstTile());
  }

  function render() {
    const k = sort.value;
    ordered = k === 'random' ? shuffle(tiles.slice()) : tiles.slice().sort(compare(k));
    hideTiles();
    const nodes: HTMLElement[] = ordered.slice();
    const spot = dividerSpot();
    if (spot) nodes.splice(nodes.indexOf(spot), 0, divider);
    lay(nodes);
    drawBleed();
    setRove(firstTile());
    drawOrder();
    window.scrollTo(0, 0);
  }

  sort.addEventListener('change', () => { render(); syncUrl(true); });
  order.addEventListener('click', e => {
    const act = (e.target as Element).closest<HTMLElement>('button')?.dataset.act;
    if (!act) return;
    if (act !== 'shuffle') {
      if (ascending === (act === 'asc')) return;
      ascending = act === 'asc';
    }
    render();
    syncUrl(true);
    order.querySelector<HTMLElement>(`[data-act="${act}"]`)?.focus();
  });
  filter.addEventListener('change', () => { applyVisibility(); setRove(firstTile()); window.scrollTo(0, 0); syncUrl(true); });

  function setQuery(value: string) {
    const terms = plain(value).split(' ').filter(Boolean);
    if (terms.join(' ') === query.join(' ')) return;
    query = terms;
    applyVisibility();
    setRove(firstTile());
    window.scrollTo(0, 0);
    syncUrl();
  }
  search.addEventListener('input', () => setQuery(search.value));
  search.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      // Esc clears the search; a second Esc leaves the field.
      if (search.value) { e.preventDefault(); search.value = ''; setQuery(''); } else search.blur();
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const li = firstTile();
      if (li) { setRove(li); link(li).focus(); } else search.blur();
    }
  });
  // "/" jumps to the search box from anywhere but a text field or the open card.
  document.addEventListener('keydown', e => {
    if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey || dialog.open) return;
    if (e.target instanceof Element && e.target.closest('input, textarea, select, [contenteditable]')) return;
    e.preventDefault();
    if (header.classList.contains('folded')) setFolded(false);
    search.focus();
    search.select();
  });

  /* ---------- Keyboard: one tab stop for the grid, arrow keys between tiles ---------- */

  let rove: HTMLLIElement | null = null;
  function setRove(li: HTMLLIElement | null) {
    if (rove === li) return;
    if (rove) link(rove).tabIndex = -1;
    rove = li;
    if (rove) link(rove).tabIndex = 0;
  }
  const isTile = (n: Element | null): n is HTMLLIElement => !!n && n !== divider && !(n as HTMLElement).hidden;
  function step(li: Element, dir: number): HTMLLIElement | null {
    let n: Element | null = li;
    do n = dir > 0 ? n.nextElementSibling : n.previousElementSibling; while (n && !isTile(n));
    return n as HTMLLIElement | null;
  }
  const firstTile = () => { const f = grid.firstElementChild; return isTile(f) ? f : f && step(f, 1); };
  const lastTile = () => { const l = grid.lastElementChild; return isTile(l) ? l : l && step(l, -1); };
  // Up and down: the tile in the next row whose centre is nearest this one's. Measured rather than
  // counted, because the "Not rated yet" row restarts the columns.
  function vertical(li: HTMLLIElement, dir: number) {
    const box = li.getBoundingClientRect();
    const mid = box.left + box.width / 2;
    let n = step(li, dir);
    while (n && Math.abs(n.getBoundingClientRect().top - box.top) < 1) n = step(n, dir);
    if (!n) return null;
    const row = n.getBoundingClientRect().top;
    let best = n, gap = Infinity;
    for (; n && Math.abs(n.getBoundingClientRect().top - row) < 1; n = step(n, dir)) {
      const r = n.getBoundingClientRect();
      const d = Math.abs(r.left + r.width / 2 - mid);
      if (d < gap) { gap = d; best = n; }
    }
    return best;
  }
  const tileOf = (t: EventTarget | null) => {
    const li = t instanceof Element ? t.closest('li') : null;
    return li && t === link(li) ? li : null;
  };
  grid.addEventListener('focusin', e => {
    const li = tileOf(e.target);
    if (li) setRove(li);
  });
  grid.addEventListener('keydown', e => {
    const li = tileOf(e.target);
    if (!li || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    const moves: Record<string, () => HTMLLIElement | null> = {
      ArrowRight: () => step(li, 1), ArrowLeft: () => step(li, -1), ArrowDown: () => vertical(li, 1),
      ArrowUp: () => vertical(li, -1), Home: firstTile, End: lastTile,
    };
    const to = moves[e.key];
    if (!to) return;
    e.preventDefault();
    settle();
    const n = to();
    if (n) { setRove(n); link(n).focus(); }
  });
  $('.skip').addEventListener('click', e => {
    e.preventDefault();
    const li = rove || firstTile();
    if (li) link(li).focus(); else search.focus();
  });

  /* ---------- Zoom ---------- */

  // The slider moves in whole columns: each notch is one column fewer, so every part of it changes the
  // grid. It runs from covers ~50px wide down to one across on a phone (three or more on a wide screen,
  // where covers top out near 400px). The chosen size is remembered as a cover width, so it carries
  // over sensibly when the window is rotated or resized.
  let wanted = Number(store.get('albums.zoom'));
  if (!Number.isFinite(wanted) || wanted < 20 || wanted > 4000) wanted = 120;
  let most = 0, fewest = 0;
  const width = () => grid.clientWidth || document.documentElement.clientWidth || 1;
  function setCols(n: number) {
    cols = n;
    drawBleed();
    grid.style.gridTemplateColumns = `repeat(${n}, minmax(0, 1fr))`;
    zoom.style.setProperty('--fill', `${+zoom.max ? (+zoom.value / +zoom.max) * 100 : 0}%`);
    zoom.setAttribute('aria-valuetext', `${n} across`);
  }
  function fitZoom() {
    const w = width();
    fewest = Math.max(1, Math.floor(w / 400));
    most = Math.max(fewest + 1, Math.floor(w / 50));
    zoom.min = '0'; zoom.max = String(most - fewest); zoom.step = '1';
    const n = Math.min(most, Math.max(fewest, Math.round(w / wanted) || fewest));
    zoom.value = String(most - n);
    setCols(n);
  }
  fitZoom();
  addEventListener('resize', fitZoom);
  zoom.addEventListener('input', () => {
    const n = most - +zoom.value;
    wanted = Math.round(width() / n);
    setCols(n);
    store.set('albums.zoom', String(wanted));
  });

  /* ---------- The bar ---------- */

  // The chevron folds the controls away (remembered between visits).
  const fold = $('#fold');
  function setFolded(on: boolean) {
    header.classList.toggle('folded', on);
    fold.setAttribute('aria-expanded', String(!on));
    fold.title = on ? 'Show controls' : 'Hide controls';
    fold.setAttribute('aria-label', fold.title);
  }
  setFolded(store.get('albums.folded') === '1');
  fold.addEventListener('click', () => {
    const on = !header.classList.contains('folded');
    header.classList.add('slides'); // it slides up when tapped open, but not on page load
    setFolded(on);
    store.set('albums.folded', on ? '1' : '0');
  });
  addEventListener('scroll', () => header.classList.toggle('scrolled', window.scrollY > 4), { passive: true });
  // Tell the CSS how tall the bar is, so focused tiles scroll clear of it.
  // Not while searching: the space it leaves under the last row would shrink, and could move the page.
  const barHeight = () => {
    if (!header.classList.contains('typing')) document.documentElement.style.setProperty('--bar-h', `${header.offsetHeight}px`);
  };
  if ('ResizeObserver' in window) new ResizeObserver(barHeight).observe(header); else barHeight();

  // On phones the bar is at the bottom, where the on-screen keyboard would cover the search box (it
  // shrinks the visual viewport, not the page). While searching, lift the bar onto the keyboard and
  // cut it down to the search box (.typing), leaving room for the results.
  const vv = window.visualViewport;
  if (vv) {
    // iOS scrolls the page to bring a focused field clear of the keyboard, which the bar does for
    // itself. Focusing with preventScroll stops that; where it doesn't, put the page back while the
    // keyboard slides up, until the page is touched or something is typed.
    let hold: number | null = null;
    let holdTimer = 0;
    const release = () => { hold = null; clearTimeout(holdTimer); };
    const box = search.closest('label') as HTMLLabelElement;
    let touched: Touch | null = null;
    box.addEventListener('touchstart', e => { touched = e.touches.length === 1 ? e.touches[0] : null; }, { passive: true });
    box.addEventListener('touchend', e => {
      const t = e.changedTouches[0];
      if (!touched || !t || !e.cancelable || document.activeElement === search) return;
      if (Math.hypot(t.clientX - touched.clientX, t.clientY - touched.clientY) > 10) return; // a swipe
      if (search.value && t.clientX > search.getBoundingClientRect().right - 40) return; // the × that clears it
      e.preventDefault();
      search.focus({ preventScroll: true });
    });
    search.addEventListener('focus', () => {
      release();
      hold = window.scrollY;
      holdTimer = window.setTimeout(release, 1000);
    });
    search.addEventListener('blur', release);
    search.addEventListener('input', release);
    addEventListener('touchstart', release, { passive: true });
    const stay = () => { if (hold !== null && Math.abs(vv.pageTop - hold) > 1) window.scrollTo(0, hold); };
    addEventListener('scroll', stay, { passive: true });

    const lift = () => {
      stay();
      const covered = document.documentElement.clientHeight - vv.height - vv.offsetTop;
      const open = document.activeElement === search && vv.scale < 1.05
        && document.documentElement.clientHeight - vv.height > 120; // more than a browser toolbar
      header.classList.toggle('typing', open);
      const up = `${open ? Math.max(0, covered) : 0}px`;
      if (header.style.getPropertyValue('--keyboard') !== up) header.style.setProperty('--keyboard', up);
    };
    // Measure on every frame while searching: iOS doesn't announce every change (its ✓ bar arrives
    // after the keyboard), and one missed leaves the box hidden behind it.
    let following = 0;
    const follow = () => {
      cancelAnimationFrame(following);
      lift();
      if (document.activeElement === search) following = requestAnimationFrame(follow);
    };
    vv.addEventListener('resize', lift);
    vv.addEventListener('scroll', lift);
    search.addEventListener('focus', follow);
    search.addEventListener('blur', follow);
  }

  /* ---------- The URL: ?sort=…&order=…&show=…&q=… for the view, #album/<slug> for the card ---------- */

  const bySpotify = new Map(tiles.map(li => [li.dataset.spotify, li]));
  const bySlug = new Map(tiles.map(li => [li.dataset.slug, li]));
  const albumIn = (hash: string) => {
    const m = /^#album\/(.+)$/.exec(hash);
    if (!m) return null;
    let id: string;
    try { id = decodeURIComponent(m[1]); } catch (err) { console.warn('Ignoring a malformed album link', err); return null; }
    return bySlug.get(id) || bySpotify.get(id) || null;
  };
  function viewUrl(hash: string) {
    const p = new URLSearchParams();
    if (sort.value !== 'random') {
      p.set('sort', sort.value);
      if (!ascending) p.set('order', 'desc');
    }
    if (filter.value !== 'all') p.set('show', filter.value);
    if (search.value.trim()) p.set('q', search.value.trim());
    const qs = p.toString();
    return location.pathname + (qs ? `?${qs}` : '') + hash;
  }
  // Typing replaces the URL a moment after the last key: Safari refuses more than ~100 updates in 30s.
  let urlTimer = 0;
  function syncUrl(now?: boolean) {
    clearTimeout(urlTimer);
    const go = () => {
      try { history.replaceState(history.state, '', viewUrl(location.hash)); } catch (err) { console.warn(err); }
    };
    if (now) go(); else urlTimer = window.setTimeout(go, 400);
  }

  function ensureSort(k: string) {
    if ([...sort.options].some(o => o.value === k)) return;
    sort.add(new Option(k === 'rating' ? 'My rating' : 'Length', k));
  }
  // Start from the URL's view.
  {
    const p = new URLSearchParams(location.search);
    const s = p.get('sort');
    if (s === 'rating' || s === 'length') ensureSort(s);
    // Set every control, even to its default: browsers restore form values on reload.
    sort.value = [...sort.options].some(o => o.value === s) ? (s as string) : 'random';
    ascending = p.get('order') !== 'desc';
    const show = p.get('show');
    filter.value = [...filter.options].some(o => o.value === show) ? (show as string) : 'all';
    search.value = p.get('q') || '';
    query = plain(search.value).split(' ').filter(Boolean);
  }
  if (tiles.some(li => li.dataset.duration)) ensureSort('length');

  render();

  /* ---------- The album card ---------- */

  // Preact draws the card's contents from `current`; this side opens and closes the dialog.
  draw(h(Card, { dialog }), dialog);

  let closingFromHistory = false;
  let fromLink = false; // the card was opened by a link or Back/Forward, not from its tile

  // how: 'push' (a click: Back closes the card), 'replace' (stepping with ← →), or 'none' (the URL is already right).
  function openCard(li: HTMLLIElement, how: 'push' | 'replace' | 'none') {
    settle(); // closing focuses the tile, and ← → step through the grid
    if (!dialog.open) fromLink = how === 'none';
    say('');
    current.value = li;
    setRove(li);
    document.title = `${li.dataset.name} by ${li.dataset.artist} · ${baseTitle}`;
    const url = viewUrl(`#album/${encodeURIComponent(li.dataset.slug || li.dataset.spotify || '')}`);
    try {
      if (how === 'push') history.pushState({ card: true }, '', url);
      else if (how === 'replace') history.replaceState(history.state, '', url);
    } catch (err) { console.warn(err); }
    if (!dialog.open) {
      dialog.showModal();
      dialog.focus();
    }
  }

  // Closing by ×, Esc or the backdrop goes Back if the card added a history entry, so Back and
  // close agree; a card opened straight from a shared link just drops the #album part.
  dialog.addEventListener('close', () => {
    const li = current.value;
    current.value = null;
    document.title = baseTitle;
    if (!closingFromHistory) {
      if (history.state?.card) history.back();
      else try { history.replaceState(null, '', viewUrl('')); } catch (err) { console.warn(err); }
    }
    closingFromHistory = false;
    // Back to the tile, or, if it's now hidden (say it was just rated while showing "Not rated"),
    // the next one along. A card that came from a shared link had no tile behind it, so don't jump
    // the page to one.
    const to = li && (li.hidden ? step(li, 1) || step(li, -1) : li);
    if (to) { setRove(to); link(to).focus({ preventScroll: fromLink }); }
  });
  addEventListener('popstate', () => {
    const li = albumIn(location.hash);
    if (li) { if (li !== current.value) openCard(li, 'none'); }
    else if (dialog.open) { closingFromHistory = true; dialog.close(); }
  });

  // A click opens the card straight away, from what's in the page. Modified clicks still open the
  // album's 1001 page.
  grid.addEventListener('click', e => {
    const a = (e.target as Element).closest('a');
    const li = a?.closest('li');
    if (!li || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button) return;
    e.preventDefault();
    openCard(li, 'push');
  });

  dialog.addEventListener('click', e => {
    if (e.target === dialog) dialog.close(); // backdrop
  });
  dialog.addEventListener('keydown', e => {
    if (e.defaultPrevented) return; // the card used it (Esc out of "Clear rating?")
    if ((e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    const li = current.value;
    if (!li || (e.target as Element).closest('.stars-edit')) return;
    // ← → step through the albums in the order the grid shows them, skipping hidden ones.
    const to = step(li, e.key === 'ArrowRight' ? 1 : -1);
    e.preventDefault();
    if (to) openCard(to, 'replace');
  });

  // Ratings changed: refilter (a tile may leave "Not rated") and move the divider.
  onChange(() => {
    if (filter.value !== 'all' && ratingsReady) applyVisibility(); else placeDivider();
  });

  /* ---------- Ratings and signing in ---------- */

  function drawAccount(me: Me | null) {
    const box = $('#account');
    box.replaceChildren();
    // Visitors get a way in; once signed in there's nothing to show.
    loginUrl.value = me && typeof me.loginUrl === 'string' && /^\/(?!\/)/.test(me.loginUrl) ? me.loginUrl : null;
    if (loginUrl.value && !me?.canWrite) {
      // Come back to this view (sort, filter, search, open card) after signing in, not a fresh one.
      const a = el('a', { textContent: 'Sign in' });
      const aim = () => { a.href = signInTo(viewUrl(location.hash)); };
      aim();
      for (const type of ['click', 'auxclick', 'contextmenu', 'focus']) a.addEventListener(type, aim);
      box.append(a);
    }
    box.hidden = !box.childElementCount;
  }

  // The ratings came with the albums; /api/me says whether this visitor can rate.
  async function loadRatings() {
    batch(() => {
      for (const [i, a] of albums.entries()) setLocal(tiles[i], ratingOf(a));
      api.value = 'ok';
    });
    ratingsReady = true;
    ensureSort('rating');
    $('.filter').hidden = false;
    // A shared link may have asked for an order or filter that needed the ratings.
    if (sort.value === 'rating') render();
    else applyVisibility();
    await loadMe();
  }

  async function loadMe() {
    try {
      const me = await getJson<Me>('/api/me');
      canWrite.value = me?.canWrite === true;
      drawAccount(me);
    } catch (err) {
      console.warn("Couldn't tell whether you're signed in.", err);
    }
  }

  // An app on the home screen can be resumed days later without loading the page again, so coming back
  // to it (or to a tab) fetches the ratings and the sign-in again.
  let refreshing = false;
  async function comeBack() {
    if (document.visibilityState !== 'visible' || refreshing || Date.now() - loadedAt < EDGE_TTL) return;
    refreshing = true;
    const asked = Date.now();
    try {
      const [fresh] = await Promise.all([getAlbums(), loadMe()]);
      loadedAt = asked;
      const byId = new Map(tiles.map(li => [li.dataset.id, li]));
      // The weekly sync added or removed albums: load the page again (the URL keeps the view).
      if ((fresh.length !== tiles.length || fresh.some(a => !byId.has(String(a.id)))) && !saving()) {
        location.reload();
        return;
      }
      refresh(fresh.flatMap((a): [HTMLElement, Rating][] => {
        const li = byId.get(String(a.id));
        return li ? [[li, ratingOf(a)]] : [];
      }), asked - EDGE_TTL);
    } catch (err) {
      console.warn("Couldn't refresh the ratings; keeping what's here.", err);
    } finally {
      refreshing = false;
    }
  }
  document.addEventListener('visibilitychange', comeBack);

  // Open the card a shared link points at.
  {
    const li = albumIn(location.hash);
    if (li) openCard(li, 'none');
    else if (location.hash.startsWith('#album/')) try { history.replaceState(null, '', viewUrl('')); } catch (err) { console.warn(err); }
  }
  loadRatings();
}

start();
