// The page's script: load the albums, keep the view (sort, order, filter, search) in step with the bar and
// the URL, and connect the parts:
//   albums.ts   the list of albums, from the API
//   view.ts     which albums to show, in what order
//   grid.ts     the tiles
//   bar.ts      the bar's own controls
//   dialog.ts   the album card (its contents are Card.tsx)
//   ratings.ts  ratings, and saving them
//   account.ts  signing in
//   refresh.ts  fetching the ratings again when the app is reopened
import { effect } from '@preact/signals';
import type { AlbumRow } from '../../src/api';
import { loadAccount } from './account';
import { fetchRows, toAlbums } from './albums';
import { drawOrder, startBar, startOrder, startZoom, unfold } from './bar';
import { cardIsOpen, startCard } from './dialog';
import { createGrid } from './grid';
import { changed } from './ratings';
import { keepFresh } from './refresh';
import { $, el, modified, setUrl } from './util';
import { arrange, divide, type Filter, readView, type Sort, select, terms, writeView } from './view';

const sort = $<HTMLSelectElement>('#sort');
const search = $<HTMLInputElement>('#q');
const filter = $<HTMLSelectElement>('#filter');
const empty = $('#empty');

async function start() {
  const loadedAt = Date.now();
  let rows: AlbumRow[];
  try {
    rows = await fetchRows();
  } catch (err) {
    console.error('The albums could not be loaded.', err);
    // A home screen app has no reload button, so offer one.
    const again = el('button', { type: 'button', className: 'text-text underline', textContent: 'Try again' });
    again.addEventListener('click', () => { again.disabled = true; start(); });
    empty.replaceChildren("The albums couldn't be loaded just now. ", again);
    empty.hidden = false;
    return;
  }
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
    const go = () => setUrl(viewUrl(location.hash));
    if (now) go(); else urlTimer = window.setTimeout(go, 400);
  }

  sort.addEventListener('change', () => {
    view.sort = sort.value as Sort;
    reorder();
    syncUrl(true);
  });
  startOrder(act => {
    if (act !== 'shuffle') {
      if (view.ascending === (act === 'asc')) return;
      view.ascending = act === 'asc';
    }
    reorder();
    syncUrl(true);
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
    if (e.key !== '/' || modified(e) || cardIsOpen()) return;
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

  /* ---------- Go ---------- */

  reorder();
  // Ratings changed: redraw their badges, refilter (a tile may leave "Not rated") and move the divider.
  effect(() => {
    if (!changed.value.length) return;
    for (const a of changed.value) grid.repaint(a);
    refilter();
  });
  const card = startCard(albums, grid, viewUrl);
  card.openLinked();
  const loadMe = () => loadAccount(viewUrl);
  loadMe();
  keepFresh(albums, loadedAt, loadMe);
}

start();
