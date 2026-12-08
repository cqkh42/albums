// The album grid: draw the tiles from the Worker's /api/albums (which reads D1), shuffle and sort them, search,
// zoom, and the album card.
(async () => {
  'use strict';
  const $ = (sel, root = document) => root.querySelector(sel);
  const grid = $('#grid');
  const sort = $('#sort');
  const order = $('#order');
  const zoom = $('#zoom');
  const search = $('#q');
  const filter = $('#filter');
  const header = $('header');
  const empty = $('#empty');
  const link = li => li.firstElementChild;
  const baseTitle = document.title;

  /* ---------- Small helpers ---------- */

  // Storage can be switched off (Safari blocks it outright in some modes): never let it stop the page.
  let storageWarned = false;
  const store = {
    get(k) {
      try { return localStorage.getItem(k); } catch (err) { warnStorage(err); return null; }
    },
    set(k, v) {
      try { localStorage.setItem(k, v); } catch (err) { warnStorage(err); }
    },
  };
  function warnStorage(err) {
    if (!storageWarned) console.warn('localStorage is unavailable; settings will not be remembered.', err);
    storageWarned = true;
  }

  const SVG = 'http://www.w3.org/2000/svg';
  function icon(name, size, cls) {
    const svg = document.createElementNS(SVG, 'svg');
    svg.setAttribute('width', size);
    svg.setAttribute('height', size);
    svg.setAttribute('aria-hidden', 'true');
    if (cls) svg.setAttribute('class', cls);
    const use = document.createElementNS(SVG, 'use');
    use.setAttribute('href', `#i-${name}`);
    svg.append(use);
    return svg;
  }
  function el(tag, props, ...children) {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children.filter(c => c != null && c !== false));
    return node;
  }

  // Only https links on hosts we expect, whatever the API sends.
  function safeUrl(url, hosts) {
    if (typeof url !== 'string') return null;
    let u;
    try { u = new URL(url); } catch (err) { console.warn('Ignoring a malformed link', url, err); return null; }
    if (u.protocol !== 'https:' || u.username || u.password || u.port) return null;
    const ok = hosts.some(h => (h.startsWith('*.') ? u.hostname.endsWith(h.slice(1)) : u.hostname === h));
    return ok ? u.href : null;
  }
  const WIKI = ['*.wikipedia.org'];

  // Case- and accent-insensitive text for search: "Björk" and "bjork", "AC/DC" and "ac dc" all meet.
  const special = { ø: 'o', æ: 'ae', œ: 'oe', ß: 'ss', ł: 'l', đ: 'd', ð: 'd', þ: 'th', ı: 'i' };
  const plain = s => s.toLowerCase().normalize('NFKD').replace(/\p{M}/gu, '')
    .replace(/[øæœßłđðþı]/g, c => special[c]).replace(/[^\p{L}\p{N}\s]/gu, '').replace(/\s+/g, ' ').trim();

  const collator = new Intl.Collator(undefined, { sensitivity: 'base', numeric: true });
  // Ignore leading punctuation ("...And Justice For All") and, for artists, a leading "The ".
  const key = (li, k) => {
    const v = (li.dataset[k] || '').replace(/^[^\p{L}\p{N}]+/u, '');
    return k === 'artist' ? v.replace(/^the\s+/i, '') : v;
  };
  const minutes = ms => `${Math.round(ms / 60000)} min`;
  const rated = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'long', year: 'numeric' });

  /* ---------- Tiles ---------- */

  const COVERS = ['i.scdn.co', 'upload.wikimedia.org', '*.mzstatic.com'];
  const PAGES = ['1001albumsgenerator.com'];
  const getJson = async u => {
    const r = await fetch(u, { headers: { accept: 'application/json' } });
    if (!r.ok) throw new Error(`${u}: HTTP ${r.status}`);
    return r.json();
  };
  const slugify = s => String(s || '').normalize('NFKD').replace(/[\u0080-\uffff]/g, '').toLowerCase()
    .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');

  // A readable, stable id for each album's #album/<slug> link: the 1001 slug ("rumours", the end of its 1001
  // page URL), with the artist added where two albums share one ("third-portishead").
  function slugs(albums) {
    const base = albums.map(a => slugify((a.url || '').split('/').pop() || a.title) || slugify(a.spotifyId));
    const counts = new Map();
    for (const b of base) counts.set(b, (counts.get(b) || 0) + 1);
    const seen = new Set();
    return albums.map((a, i) => {
      let s = counts.get(base[i]) === 1 ? base[i] : `${base[i]}-${slugify(a.artist)}`.replace(/^-+|-+$/g, '');
      if (seen.has(s)) s = slugify(a.spotifyId) || `${s}-${seen.size}`; // same title, same artist
      seen.add(s);
      return s;
    });
  }

  function tile(a, slug) {
    const year = Number.isInteger(a.year) ? String(a.year) : '';
    const label = `${a.title} by ${a.artist}${year ? ` (${year})` : ''}`;
    const images = (Array.isArray(a.covers) ? a.covers : [])
      .filter(i => i && Number.isInteger(i.width) && safeUrl(i.url, COVERS))
      .sort((x, y) => x.width - y.width);
    let img;
    if (images.length) {
      // Default to the ~300px cover; srcset lets the browser drop to 64px or step up to 640px. sizes="auto" sizes
      // the download to the tile's real width at the current zoom (Chromium); others fall back to 150px.
      img = el('img', {
        loading: 'lazy', decoding: 'async', width: 300, height: 300, alt: label, sizes: 'auto, 150px',
        srcset: images.map(i => `${i.url} ${i.width}w`).join(', '),
        src: (images.find(i => i.width >= 250) || images.at(-1)).url,
      });
    } else {
      img = el('span', { className: 'missing' }, el('span', { textContent: a.title }), el('span', { textContent: a.artist }));
    }
    const li = el('li', {}, el('a', { href: safeUrl(a.url, PAGES) || '#', title: label }, img));
    Object.assign(li.dataset, { spotify: /^[A-Za-z0-9]+$/.test(a.spotifyId || '') ? a.spotifyId : '', slug, artist: a.artist, name: a.title, year });
    if (Number.isInteger(a.id)) li.dataset.id = a.id;
    const w = safeUrl(a.wikipediaUrl, WIKI);
    if (w) li.dataset.wiki = w; // the card's Wikipedia button uses it
    if (Number.isFinite(a.durationMs) && a.durationMs > 0) li.dataset.duration = a.durationMs;
    return li;
  }

  let albums;
  try {
    albums = location.protocol === 'file:' ? [] : await getJson('/api/albums');
    if (!Array.isArray(albums)) throw new Error('/api/albums: not a list');
    albums = albums.filter(a => a && typeof a.title === 'string' && typeof a.artist === 'string');
  } catch (err) {
    console.error('The albums could not be loaded.', err);
    empty.textContent = "The albums couldn't be loaded just now.";
    empty.hidden = false;
    return;
  }
  const names = slugs(albums);
  grid.append(...albums.map((a, i) => tile(a, names[i])));
  const tiles = [...grid.children];

  /* ---------- Covers ---------- */

  // Fade covers in as they arrive. "load" doesn't bubble, so listen in the capture phase.
  function failed(img) {
    const li = img.closest('li');
    if (!li || li.classList.contains('failed')) return;
    li.classList.add('failed');
    link(li).append(el('span', { className: 'missing' }, el('span', { textContent: li.dataset.name || '' }),
      el('span', { textContent: li.dataset.artist || '' })));
  }
  grid.addEventListener('load', e => e.target.tagName === 'IMG' && e.target.classList.add('in'), true);
  grid.addEventListener('error', e => e.target.tagName === 'IMG' && failed(e.target), true);
  for (const img of grid.querySelectorAll('img')) {
    if (img.complete) img.naturalWidth ? img.classList.add('in') : img.currentSrc && failed(img);
  }

  /* ---------- Sorting, the Show filter and search ---------- */

  // The order labels read naturally for each sort.
  const words = { artist: ['A–Z', 'Z–A'], name: ['A–Z', 'Z–A'], year: ['Oldest', 'Newest'], rating: ['Highest', 'Lowest'], length: ['Shortest', 'Longest'] };
  let ascending = true;
  let query = []; // search terms, already plain()
  let ratingsReady = false;

  function shuffle(a) {
    for (let i = a.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [a[i], a[j]] = [a[j], a[i]];
    }
    return a;
  }

  function compare(k) {
    if (k === 'length') {
      // Albums without a known length always go last.
      const byArtist = compare('artist');
      return (a, b) => {
        const la = +a.dataset.duration || 0, lb = +b.dataset.duration || 0;
        if (la !== lb) return !la ? 1 : !lb ? -1 : ascending ? la - lb : lb - la;
        return byArtist(a, b);
      };
    }
    if (k === 'rating') {
      // Unrated albums always go last; favourites lead within each star count.
      const byArtist = compare('artist');
      const score = li => li.dataset.rating ? +li.dataset.rating * 2 + (li.dataset.fav ? 1 : 0) : -1;
      return (a, b) => {
        const sa = score(a), sb = score(b);
        if (sa !== sb) return sa < 0 ? 1 : sb < 0 ? -1 : ascending ? sb - sa : sa - sb;
        return byArtist(a, b);
      };
    }
    const fields = { artist: ['artist', 'year', 'name'], name: ['name', 'artist'], year: ['year', 'artist', 'name'] }[k];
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
      order.replaceChildren(el('button', { type: 'button', className: 'shuffle', title: 'Shuffle again' },
        icon('shuffle', 15), el('span', { textContent: 'Shuffle' })));
      order.firstChild.dataset.act = 'shuffle';
      return;
    }
    const [a, d] = words[k];
    const button = (act, label, name, pressed) => {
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
  function placeDivider() {
    divider.remove();
    if (sort.value !== 'rating' || !ratingsReady) return;
    const shown = tiles.filter(li => !li.hidden);
    const unrated = shown.filter(li => !li.dataset.rating);
    if (!unrated.length || unrated.length === shown.length) return;
    // The first unrated tile in grid order (tiles[] is in page order, not grid order).
    let first = null;
    for (const li of grid.children) if (!li.hidden && li !== divider && !li.dataset.rating) { first = li; break; }
    divider.textContent = `Not rated yet · ${unrated.length}`;
    grid.insertBefore(divider, first);
  }

  const hay = new Map();
  const haystack = li => {
    let h = hay.get(li);
    if (h === undefined) {
      h = plain(`${li.dataset.name} ${li.dataset.artist}`);
      hay.set(li, h);
    }
    return h;
  };
  function shows(li) {
    const f = ratingsReady ? filter.value : 'all';
    if (f === 'rated' && !li.dataset.rating) return false;
    if (f === 'unrated' && li.dataset.rating) return false;
    if (f === 'favourite' && !li.dataset.fav) return false;
    return !query.length || query.every(t => haystack(li).includes(t));
  }

  // Hide what the Show filter and search leave out, then fix up the divider and the grid's tab stop.
  function applyVisibility() {
    let any = false;
    for (const li of tiles) {
      const hide = !shows(li);
      if (li.hidden !== hide) li.hidden = hide;
      any ||= !hide;
    }
    empty.hidden = any;
    placeDivider();
    if (!rove || rove.hidden) setRove(firstTile());
  }

  function render() {
    const k = sort.value;
    grid.append(...(k === 'random' ? shuffle(tiles.slice()) : tiles.slice().sort(compare(k))));
    applyVisibility();
    setRove(firstTile());
    drawOrder();
    window.scrollTo(0, 0);
  }

  sort.addEventListener('change', () => { render(); syncUrl(true); });
  order.addEventListener('click', e => {
    const act = e.target.closest('button')?.dataset.act;
    if (!act) return;
    if (act !== 'shuffle') {
      if (ascending === (act === 'asc')) return;
      ascending = act === 'asc';
    }
    render();
    syncUrl(true);
    order.querySelector(`[data-act="${act}"]`)?.focus();
  });
  filter.addEventListener('change', () => { applyVisibility(); setRove(firstTile()); window.scrollTo(0, 0); syncUrl(true); });

  function setQuery(value) {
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

  let rove = null;
  function setRove(li) {
    if (rove === li) return;
    if (rove) link(rove).tabIndex = -1;
    rove = li;
    if (rove) link(rove).tabIndex = 0;
  }
  const isTile = n => n && n !== divider && !n.hidden;
  function step(li, dir) {
    let n = li;
    do n = dir > 0 ? n.nextElementSibling : n.previousElementSibling; while (n && !isTile(n));
    return n;
  }
  const firstTile = () => { const f = grid.firstElementChild; return isTile(f) ? f : f && step(f, 1); };
  const lastTile = () => { const l = grid.lastElementChild; return isTile(l) ? l : l && step(l, -1); };
  // Up and down: the tile in the next row whose centre is nearest this one's. Measured rather than
  // counted, because the "Not rated yet" row restarts the columns.
  function vertical(li, dir) {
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
  for (const li of tiles) link(li).tabIndex = -1;
  grid.addEventListener('focusin', e => {
    const li = e.target.closest('li');
    if (li && e.target === link(li)) setRove(li);
  });
  grid.addEventListener('keydown', e => {
    const li = e.target.closest('li');
    if (!li || e.target !== link(li) || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    const to = { ArrowRight: () => step(li, 1), ArrowLeft: () => step(li, -1), ArrowDown: () => vertical(li, 1),
      ArrowUp: () => vertical(li, -1), Home: firstTile, End: lastTile }[e.key];
    if (!to) return;
    e.preventDefault();
    const n = to();
    if (n) { setRove(n); link(n).focus(); }
  });
  $('.skip').addEventListener('click', e => {
    e.preventDefault();
    const li = rove || firstTile();
    if (li) link(li).focus(); else search.focus();
  });

  /* ---------- Zoom ---------- */

  // The slider moves in whole columns: each notch is one column fewer, so every
  // part of it changes the grid. It runs from covers ~50px wide down to one
  // across on a phone (three or more on a wide screen, where covers top out
  // near 400px). The chosen size is remembered as a cover width, so it carries
  // over sensibly when the window is rotated or resized.
  let wanted = Number(store.get('albums.zoom'));
  if (!Number.isFinite(wanted) || wanted < 20 || wanted > 4000) wanted = 120;
  let most = 0, fewest = 0;
  const width = () => grid.clientWidth || document.documentElement.clientWidth || 1;
  function setCols(n) {
    grid.style.gridTemplateColumns = `repeat(${n}, minmax(0, 1fr))`;
    zoom.style.setProperty('--fill', `${+zoom.max ? (zoom.value / zoom.max) * 100 : 0}%`);
    zoom.setAttribute('aria-valuetext', `${n} across`);
  }
  function fitZoom() {
    const w = width();
    fewest = Math.max(1, Math.floor(w / 400));
    most = Math.max(fewest + 1, Math.floor(w / 50));
    zoom.min = 0; zoom.max = most - fewest; zoom.step = 1;
    const n = Math.min(most, Math.max(fewest, Math.round(w / wanted) || fewest));
    zoom.value = most - n;
    setCols(n);
  }
  fitZoom();
  addEventListener('resize', fitZoom);
  zoom.addEventListener('input', () => {
    const n = most - zoom.value;
    wanted = Math.round(width() / n);
    setCols(n);
    store.set('albums.zoom', wanted);
  });

  /* ---------- The bar ---------- */

  // The chevron folds the controls away (remembered between visits).
  const fold = $('#fold');
  function setFolded(on) {
    header.classList.toggle('folded', on);
    fold.setAttribute('aria-expanded', String(!on));
    fold.title = on ? 'Show controls' : 'Hide controls';
    fold.setAttribute('aria-label', fold.title);
  }
  setFolded(store.get('albums.folded') === '1');
  fold.addEventListener('click', () => {
    const on = !header.classList.contains('folded');
    setFolded(on);
    store.set('albums.folded', on ? '1' : '0');
  });
  addEventListener('scroll', () => header.classList.toggle('scrolled', window.scrollY > 4), { passive: true });
  // Tell the CSS how tall the bar is, so focused tiles scroll clear of it.
  const barHeight = () => document.documentElement.style.setProperty('--bar-h', `${header.offsetHeight}px`);
  if ('ResizeObserver' in window) new ResizeObserver(barHeight).observe(header); else barHeight();

  /* ---------- The URL: ?sort=…&order=…&show=…&q=… for the view, #album/<slug> for the card ---------- */

  const bySpotify = new Map(tiles.map(li => [li.dataset.spotify, li]));
  const bySlug = new Map(tiles.map(li => [li.dataset.slug, li]));
  const albumIn = hash => {
    const m = /^#album\/(.+)$/.exec(hash);
    if (!m) return null;
    let id;
    try { id = decodeURIComponent(m[1]); } catch (err) { console.warn('Ignoring a malformed album link', err); return null; }
    return bySlug.get(id) || bySpotify.get(id) || null;
  };
  function viewUrl(hash) {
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
  function syncUrl(now) {
    clearTimeout(urlTimer);
    const go = () => {
      try { history.replaceState(history.state, '', viewUrl(location.hash)); } catch (err) { console.warn(err); }
    };
    if (now) go(); else urlTimer = setTimeout(go, 400);
  }

  // Start from the URL's view.
  {
    const p = new URLSearchParams(location.search);
    const s = p.get('sort');
    if (s === 'rating' || s === 'length') ensureSort(s);
    // Set every control, even to its default: browsers restore form values on reload.
    sort.value = [...sort.options].some(o => o.value === s) ? s : 'random';
    ascending = p.get('order') !== 'desc';
    const show = p.get('show');
    filter.value = [...filter.options].some(o => o.value === show) ? show : 'all';
    search.value = p.get('q') || '';
    query = plain(search.value).split(' ').filter(Boolean);
  }
  function ensureSort(k) {
    if ([...sort.options].some(o => o.value === k)) return;
    sort.add(new Option(k === 'rating' ? 'My rating' : 'Length', k));
  }
  if (tiles.some(li => li.dataset.duration)) ensureSort('length');

  render();

  /* ---------- The album card ---------- */

  const dialog = $('#card');
  const cover = $('.d-cover', dialog);
  const ratingBox = $('.d-rating', dialog);
  const starsEdit = $('.stars-edit', dialog);
  const starsView = $('.stars-view', dialog);
  const unratedText = $('.d-unrated', dialog);
  const heart = $('button.heart', dialog);
  const heartView = $('.heart-view', dialog);
  const when = $('.d-when', dialog);
  const note = $('.d-note', dialog);
  const clearBtn = $('[data-act="clear"]', dialog);
  const confirmBox = $('.confirm', dialog);
  const oneLink = $('.d-link', dialog);
  const wiki = $('.wiki', dialog);
  const spotify = $('.spotify', dialog);

  for (let n = 1; n <= 5; n++) {
    const b = el('button', { type: 'button', title: String(n) }, icon('star', 26));
    b.dataset.star = n;
    b.setAttribute('role', 'radio');
    b.setAttribute('aria-label', `${n} star${n > 1 ? 's' : ''}`);
    starsEdit.append(b);
    starsView.append(icon('star', 24));
  }
  const starButtons = [...starsEdit.children];

  let api = 'loading'; // then 'ok' or 'failed'
  let canWrite = false;
  let current = null; // the tile whose card is open
  let closingFromHistory = false;
  let fromLink = false; // the card was opened by a link or Back/Forward, not from its tile

  const readLocal = li => ({
    rating: +li.dataset.rating || 0,
    favourite: !!li.dataset.fav,
    ratedAt: li.dataset.ratedAt || null,
  });
  function setLocal(li, r) {
    const rating = Number.isInteger(r?.rating) && r.rating >= 1 && r.rating <= 5 ? r.rating : 0;
    if (rating) {
      li.dataset.rating = rating;
      if (r.favourite) li.dataset.fav = '1'; else delete li.dataset.fav;
      if (typeof r.ratedAt === 'string') li.dataset.ratedAt = r.ratedAt; else delete li.dataset.ratedAt;
    } else {
      delete li.dataset.rating; delete li.dataset.fav; delete li.dataset.ratedAt;
    }
    paint(li);
  }
  // The badge in the corner of a rated tile.
  function paint(li) {
    li.querySelector('.badge')?.remove();
    const r = readLocal(li);
    if (!r.rating) return;
    const seen = el('span', {}, icon('star', 11, 'star'), String(r.rating), r.favourite && icon('heart', 11, 'fav'));
    seen.setAttribute('aria-hidden', 'true');
    const said = el('span', { className: 'sr', textContent: `Rated ${r.rating} of 5${r.favourite ? ', a favourite' : ''}` });
    li.append(el('span', { className: 'badge' }, seen, said));
  }

  let noteTimer = 0;
  function say(text, kind) {
    clearTimeout(noteTimer);
    note.className = `d-note${kind ? ` ${kind}` : ''}`;
    note.textContent = text;
    // A quiet "Saved" that fades away on its own.
    if (kind === 'ok') {
      noteTimer = setTimeout(() => {
        note.classList.add('fade');
        noteTimer = setTimeout(() => note.textContent === text && say(''), 400);
      }, 1400);
    }
  }

  function drawRating() {
    const li = current;
    if (!li) return;
    const r = readLocal(li);
    const edit = canWrite && !!li.dataset.id;
    ratingBox.classList.toggle('pending', api === 'loading');
    ratingBox.hidden = api === 'failed';
    starsEdit.hidden = !edit;
    starsView.hidden = edit || !r.rating;
    unratedText.hidden = edit || !!r.rating;
    heart.hidden = !edit;
    heartView.hidden = edit || !r.favourite;
    if (edit) {
      for (const b of starButtons) {
        const n = +b.dataset.star;
        b.classList.toggle('on', n <= r.rating);
        b.setAttribute('aria-checked', String(n === r.rating));
        // One tab stop: the chosen star, or the first when there's none.
        b.tabIndex = n === (r.rating || 1) ? 0 : -1;
      }
      heart.setAttribute('aria-pressed', String(r.favourite));
      heart.disabled = !r.rating;
      heart.title = r.rating ? 'Favourite' : 'Rate it first to favourite it';
    } else if (r.rating) {
      starsView.setAttribute('aria-label', `Rated ${r.rating} of 5`);
      for (const [i, s] of [...starsView.children].entries()) s.classList.toggle('on', i < r.rating);
    }
    const d = r.rating && r.ratedAt ? new Date(r.ratedAt) : null;
    when.hidden = !(d && !Number.isNaN(d.getTime()));
    when.textContent = when.hidden ? '' : `Rated ${rated.format(d)}`;
    clearBtn.hidden = !edit || !r.rating || !confirmBox.hidden;
    if (!edit || !r.rating) endConfirm(false);
    if (api === 'failed' && !note.textContent) say("Ratings couldn't be loaded just now.");
  }

  function fillCard(li) {
    const img = li.querySelector('img');
    const urls = img ? img.srcset.split(',').map(s => s.trim().split(/\s+/)).filter(p => p[0])
      .sort((a, b) => Number.parseInt(b[1], 10) - Number.parseInt(a[1], 10)) : [];
    const small = img && (img.currentSrc || img.getAttribute('src'));
    cover.hidden = !small;
    cover.src = small || '';
    // Swap in the largest cover once it loads.
    const big = urls[0]?.[0];
    if (big && big !== small) {
      const pre = new Image();
      pre.onload = () => { if (current === li) { cover.src = big; cover.hidden = false; } };
      pre.src = big;
    }
    $('.d-title', dialog).textContent = li.dataset.name || '';
    $('.d-meta', dialog).textContent =
      [li.dataset.artist, li.dataset.year, li.dataset.duration && minutes(+li.dataset.duration)].filter(Boolean).join(' · ');
    const href = link(li).getAttribute('href');
    oneLink.hidden = !href || href === '#';
    oneLink.href = oneLink.hidden ? '#' : href;
    // The 1001 data has the article for albums the project has generated; search for the rest.
    wiki.href = li.dataset.wiki ||
      `https://en.wikipedia.org/w/index.php?search=${encodeURIComponent(`${li.dataset.name} ${li.dataset.artist} album`)}`;
    // open.spotify.com links hand off to the Spotify app on phones.
    spotify.hidden = !li.dataset.spotify;
    spotify.href = li.dataset.spotify ? `https://open.spotify.com/album/${encodeURIComponent(li.dataset.spotify)}` : '#';
    document.title = `${li.dataset.name} by ${li.dataset.artist} · ${baseTitle}`;
    endConfirm(false);
    say('');
    drawRating();
  }
  cover.addEventListener('error', () => { cover.hidden = true; });

  // how: 'push' (a click: Back closes the card), 'replace' (stepping with ← →), or 'none' (the URL is already right).
  function openCard(li, how) {
    if (!dialog.open) fromLink = how === 'none';
    current = li;
    setRove(li);
    fillCard(li);
    const url = viewUrl(`#album/${encodeURIComponent(li.dataset.slug || li.dataset.spotify)}`);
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
    const li = current;
    current = null;
    endConfirm(false);
    document.title = baseTitle;
    if (!closingFromHistory) {
      if (history.state?.card) history.back();
      else try { history.replaceState(null, '', viewUrl('')); } catch (err) { console.warn(err); }
    }
    closingFromHistory = false;
    // Back to the tile, or, if it's now hidden (say it was just rated while showing "Not rated"),
    // the next one along.
    // A card that came from a shared link had no tile behind it, so don't jump the page to one.
    const to = li && (li.hidden ? step(li, 1) || step(li, -1) : li);
    if (to) { setRove(to); link(to).focus({ preventScroll: fromLink }); }
  });
  addEventListener('popstate', () => {
    const li = albumIn(location.hash);
    if (li) { if (li !== current) openCard(li, 'none'); }
    else if (dialog.open) { closingFromHistory = true; dialog.close(); }
  });

  // A click opens the card straight away, from what's in the page; ratings fill in when the API answers.
  // Modified clicks still open the album's 1001 page.
  grid.addEventListener('click', e => {
    const a = e.target.closest('a');
    const li = a?.closest('li');
    if (!li || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button) return;
    e.preventDefault();
    openCard(li, 'push');
  });

  dialog.addEventListener('click', e => {
    if (e.target === dialog) return dialog.close(); // backdrop
    const act = e.target.closest('[data-act]')?.dataset.act;
    if (act === 'close') dialog.close();
    else if (act === 'fav' && current?.dataset.rating) {
      const r = readLocal(current);
      change(current, { rating: r.rating, favourite: !r.favourite, ratedAt: r.ratedAt });
    } else if (act === 'clear') startConfirm();
    else if (act === 'clear-no') endConfirm(true);
    else if (act === 'clear-yes' && current) { endConfirm(false); change(current, null); dialog.focus(); }
  });
  dialog.addEventListener('keydown', e => {
    if (e.key === 'Escape' && !confirmBox.hidden) {
      // Esc backs out of "Clear rating?" rather than closing the card.
      e.preventDefault();
      endConfirm(true);
      return;
    }
    if ((e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    if (!current || starsEdit.contains(e.target)) return;
    // ← → step through the albums in the order the grid shows them, skipping hidden ones.
    const to = step(current, e.key === 'ArrowRight' ? 1 : -1);
    e.preventDefault();
    if (to) openCard(to, 'replace');
  });

  // Clearing a rating asks first, in place.
  function startConfirm() {
    clearBtn.hidden = true;
    confirmBox.hidden = false;
    $('[data-act="clear-no"]', confirmBox).focus();
  }
  function endConfirm(refocus) {
    if (confirmBox.hidden) return;
    confirmBox.hidden = true;
    if (current) clearBtn.hidden = !(canWrite && current.dataset.id && current.dataset.rating);
    if (refocus && !clearBtn.hidden) clearBtn.focus();
  }

  // Stars: a radio group. Arrow keys move and choose; click or Space/Enter chooses.
  function rate(n) {
    if (!current || !n) return;
    const r = readLocal(current);
    if (n !== r.rating) change(current, { rating: n, favourite: r.favourite, ratedAt: new Date().toISOString() });
  }
  starsEdit.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b) return;
    starsEdit.classList.add('settled');
    rate(+b.dataset.star);
  });
  starsEdit.addEventListener('keydown', e => {
    const at = +e.target.closest('button')?.dataset.star;
    if (!at || e.altKey || e.ctrlKey || e.metaKey) return;
    const moves = { ArrowRight: at + 1, ArrowUp: at + 1, ArrowLeft: at - 1, ArrowDown: at - 1, Home: 1, End: 5 };
    if (!(e.key in moves)) return;
    e.preventDefault();
    const n = Math.min(5, Math.max(1, moves[e.key]));
    rate(n);
    starButtons[n - 1].focus();
  });
  starsEdit.addEventListener('mouseover', e => {
    const n = +e.target.closest('button')?.dataset.star || 0;
    if (starsEdit.dataset.hover !== String(n)) starsEdit.classList.remove('settled');
    starsEdit.dataset.hover = n;
    for (const b of starButtons) b.classList.toggle('hover', +b.dataset.star <= n);
  });
  starsEdit.addEventListener('mouseleave', () => { starsEdit.classList.remove('settled'); delete starsEdit.dataset.hover; });

  /* ---------- Saving ---------- */

  // Each album saves one request at a time, so the server sees changes in the order they were made.
  // A change made while a request is out is sent when it returns. The screen shows the latest
  // change; if a save fails and nothing newer has been asked for, it goes back to what the server
  // last confirmed.
  const saves = new Map(); // album id -> { confirmed, seq, busy }

  function change(li, next) {
    const id = li.dataset.id;
    if (!id) return;
    let s = saves.get(id);
    if (!s) {
      s = { confirmed: readLocal(li), seq: 0, busy: false };
      saves.set(id, s);
    }
    s.seq++;
    setLocal(li, next);
    if (li === current) { say(''); drawRating(); }
    afterChange();
    flush(li, s);
  }

  // What to send to move the server from `have` to `want`, or null if they already agree.
  function request(want, have) {
    if (!want.rating) return have.rating ? { method: 'DELETE' } : null;
    const body = {};
    if (want.rating !== have.rating) body.rating = want.rating;
    if (want.favourite !== have.favourite) body.favourite = want.favourite;
    return Object.keys(body).length ? { method: 'PUT', body } : null;
  }

  class SaveError extends Error {}
  async function send(id, req) {
    const res = await fetch(`/api/admin/ratings/${encodeURIComponent(id)}`, {
      method: req.method,
      headers: req.body ? { 'content-type': 'application/json', accept: 'application/json' } : { accept: 'application/json' },
      body: req.body ? JSON.stringify(req.body) : undefined,
      // An expired Access session answers with a redirect to the sign-in page; don't follow it.
      redirect: 'manual',
    });
    if (res.type === 'opaqueredirect' || res.status === 401 || res.status === 403) {
      throw new SaveError('Your sign-in has expired: reload the page and sign in again.');
    }
    if (!res.ok) {
      const detail = await res.json().catch(() => ({}));
      throw new SaveError(typeof detail.error === 'string' ? detail.error : res.statusText || `HTTP ${res.status}`);
    }
    if (req.method === 'DELETE') return { rating: 0, favourite: false, ratedAt: null };
    const r = await res.json();
    return { rating: r.rating, favourite: !!r.favourite, ratedAt: r.ratedAt ?? null };
  }

  async function flush(li, s) {
    if (s.busy) return;
    s.busy = true;
    let error = null;
    for (;;) {
      const req = request(readLocal(li), s.confirmed);
      if (!req) break;
      const seq = s.seq;
      try {
        s.confirmed = await send(li.dataset.id, req);
        if (s.seq === seq) break; // nothing newer: done
      } catch (err) {
        console.warn('Could not save the rating', err);
        if (s.seq === seq) { error = err; break; } // nothing newer: give up and revert
        // Otherwise send the newer change.
      }
    }
    s.busy = false;
    // Show what the server holds: its timestamps on success, the last confirmed value on failure.
    setLocal(li, s.confirmed);
    afterChange();
    if (li !== current) return;
    drawRating();
    if (error) {
      say(error instanceof SaveError ? `Couldn't save. ${error.message.replace(/\.?$/, '.')}`
        : "Couldn't save. Check your connection, or reload the page and sign in again.", 'err');
    } else say('Saved', 'ok');
  }

  // Ratings changed: refilter (a tile may leave "Not rated") and move the divider.
  function afterChange() {
    if (filter.value !== 'all' && ratingsReady) applyVisibility(); else placeDivider();
  }

  /* ---------- Ratings and signing in ---------- */

  function drawAccount(me) {
    const box = $('#account');
    box.replaceChildren();
    // Visitors get a way in; once signed in there's nothing to show.
    const url = me && !me.canWrite && typeof me.loginUrl === 'string' && /^\/(?!\/)/.test(me.loginUrl) ? me.loginUrl : null;
    if (url) box.append(el('a', { href: url, textContent: 'Sign in' }));
    box.hidden = !box.childElementCount;
  }

  // The ratings came with the albums; /api/me says whether this visitor can rate.
  async function loadRatings() {
    for (const [i, a] of albums.entries()) setLocal(tiles[i], a);
    api = 'ok';
    ratingsReady = true;
    ensureSort('rating');
    $('.filter').hidden = false;
    // A shared link may have asked for an order or filter that needed the ratings.
    if (sort.value === 'rating') render();
    else applyVisibility();
    drawRating();
    try {
      const me = await getJson('/api/me');
      canWrite = me?.canWrite === true;
      drawAccount(me);
    } catch (err) {
      console.warn("Couldn't tell whether you're signed in.", err);
    }
    drawRating();
  }

  // Open the card a shared link points at.
  {
    const li = albumIn(location.hash);
    if (li) openCard(li, 'none');
    else if (location.hash.startsWith('#album/')) try { history.replaceState(null, '', viewUrl('')); } catch (err) { console.warn(err); }
  }
  loadRatings();
})();
