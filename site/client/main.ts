// The page's script: load the albums, keep the view (sort, order, filter, search) in step with the bar and
// the URL, and connect the parts:
//   albums.ts   the list of albums, from the API
//   view.ts     which albums to show, in what order
//   grid.ts     the tiles
//   bar.ts      the bar's own controls
//   dialog.ts   the album card (its contents are Card.tsx)
//   ratings.ts  ratings, and saving them
import { fetchRows, getJson, type Row, tidyRating, toAlbums } from './albums';
import { drawOrder, startBar, startZoom, unfold } from './bar';
import { cardIsOpen, startCard } from './dialog';
import { createGrid } from './grid';
import { api, canWrite, loginUrl, onChange, refresh, saving, signInTo } from './ratings';
import { $, el } from './util';
import { arrange, divide, type Filter, readView, type Sort, select, terms, writeView } from './view';

interface Me { canWrite?: boolean; loginUrl?: string }

const sort = $<HTMLSelectElement>('#sort');
const order = $('#order');
const search = $<HTMLInputElement>('#q');
const filter = $<HTMLSelectElement>('#filter');
const empty = $('#empty');

// How long the Worker's edge cache may hold /api/albums (ALBUMS_EDGE_TTL in src/index.ts).
const EDGE_TTL = 60_000;

async function start() {
  let loadedAt = Date.now();
  let rows: Row[];
  try {
    rows = location.protocol === 'file:' ? [] : await fetchRows();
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
  api.value = 'ok';
  empty.textContent = 'No matches';
  const albums = toAlbums(rows);
  const grid = createGrid(albums, a => card.open(a, 'push'));
  startZoom(grid);
  startBar();

  /* ---------- The view ---------- */

  const view = readView(location.search);
  if (view.sort === 'length' || albums.some(a => a.durationMs)) sort.add(new Option('Length', 'length'));
  sort.add(new Option('My rating', 'rating'));
  // Set every control, even to its default: browsers restore form values on reload.
  sort.value = view.sort;
  filter.value = view.filter;
  search.value = view.search;
  $('.filter').hidden = false;

  let ordered = albums;
  const shown = () => {
    const some = select(ordered, view);
    empty.hidden = some.length > 0;
    return some;
  };
  // Put the albums in a new order.
  function reorder() {
    ordered = arrange(albums, view);
    const some = shown();
    grid.draw(ordered, some, divide(some, view.sort));
    drawOrder(view);
  }
  // Keep the order, but show what the filter and search now let through.
  function refilter() {
    const some = shown();
    grid.show(some, divide(some, view.sort));
  }

  const viewUrl = (hash: string) => location.pathname + writeView(view) + hash;
  // Typing replaces the URL a moment after the last key: Safari refuses more than ~100 updates in 30s.
  let urlTimer = 0;
  function syncUrl(now?: boolean) {
    clearTimeout(urlTimer);
    const go = () => {
      try { history.replaceState(history.state, '', viewUrl(location.hash)); } catch (err) { console.warn(err); }
    };
    if (now) go(); else urlTimer = window.setTimeout(go, 400);
  }

  sort.addEventListener('change', () => {
    view.sort = sort.value as Sort;
    reorder();
    syncUrl(true);
  });
  order.addEventListener('click', e => {
    const act = (e.target as Element).closest<HTMLElement>('button')?.dataset.act;
    if (!act) return;
    if (act !== 'shuffle') {
      if (view.ascending === (act === 'asc')) return;
      view.ascending = act === 'asc';
    }
    reorder();
    syncUrl(true);
    order.querySelector<HTMLElement>(`[data-act="${act}"]`)?.focus();
  });
  filter.addEventListener('change', () => {
    view.filter = filter.value as Filter;
    refilter();
    grid.toTop();
    syncUrl(true);
  });

  /* ---------- Search ---------- */

  function setSearch(text: string) {
    const same = terms(text).join(' ') === terms(view.search).join(' ');
    view.search = text;
    if (same) return;
    refilter();
    grid.toTop();
    syncUrl();
  }
  search.addEventListener('input', () => setSearch(search.value));
  search.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      // Esc clears the search; a second Esc leaves the field.
      if (search.value) { e.preventDefault(); search.value = ''; setSearch(''); } else search.blur();
    } else if (e.key === 'Enter') {
      e.preventDefault();
      if (!grid.focusFirst()) search.blur();
    }
  });
  // "/" jumps to the search box from anywhere but a text field or the open card.
  document.addEventListener('keydown', e => {
    if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey || cardIsOpen()) return;
    if (e.target instanceof Element && e.target.closest('input, textarea, select, [contenteditable]')) return;
    e.preventDefault();
    unfold();
    search.focus();
    search.select();
  });
  $('.skip').addEventListener('click', e => {
    e.preventDefault();
    if (!grid.focusCurrent()) search.focus();
  });

  /* ---------- Ratings and signing in ---------- */

  // Ratings changed: redraw their badges, refilter (a tile may leave "Not rated") and move the divider.
  onChange(changed => {
    for (const a of changed) grid.repaint(a);
    refilter();
  });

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

  // /api/me says whether this visitor can rate.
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
  const byId = new Map(albums.map(a => [a.id, a]));
  let refreshing = false;
  async function comeBack() {
    if (document.visibilityState !== 'visible' || refreshing || Date.now() - loadedAt < EDGE_TTL) return;
    refreshing = true;
    const asked = Date.now();
    try {
      const [fresh] = await Promise.all([fetchRows(), loadMe()]);
      loadedAt = asked;
      // The weekly sync added or removed albums: load the page again (the URL keeps the view).
      if ((fresh.length !== albums.length || fresh.some(r => !byId.has(r.id ?? null))) && !saving()) {
        location.reload();
        return;
      }
      refresh(fresh.flatMap(r => {
        const a = byId.get(r.id ?? null);
        return a ? [[a, tidyRating(r)] as const] : [];
      }), asked - EDGE_TTL);
    } catch (err) {
      console.warn("Couldn't refresh the ratings; keeping what's here.", err);
    } finally {
      refreshing = false;
    }
  }
  document.addEventListener('visibilitychange', comeBack);

  reorder();
  const card = startCard(albums, grid, viewUrl);
  card.openLinked();
  loadMe();
}

start();
