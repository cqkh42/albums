// The album grid: one tile per album, drawn once and then put in whatever order it's given. Also the
// badges, the covers fading in, the first row's reflection behind the status bar, and keyboard moves.
import type { Album } from './albums';
import { $, el, icon } from './util';
import type { Divider } from './view';

const link = (li: Element) => li.firstElementChild as HTMLAnchorElement;
const missing = (name: string, artist: string) =>
  el('span', { className: 'missing' }, el('span', { textContent: name }), el('span', { textContent: artist }));

function tile(a: Album) {
  const label = `${a.title} by ${a.artist}${a.year === null ? '' : ` (${a.year})`}`;
  let img: HTMLElement;
  if (a.covers.length) {
    // Default to the ~300px cover; srcset lets the browser drop to 64px or step up to 640px. sizes="auto" sizes
    // the download to the tile's real width at the current zoom (Chromium); others fall back to 150px.
    img = el('img', {
      loading: 'lazy', decoding: 'async', width: 300, height: 300, alt: label, sizes: 'auto, 150px',
      srcset: a.covers.map(c => `${c.url} ${c.width}w`).join(', '),
      src: (a.covers.find(c => c.width >= 250) || a.covers[a.covers.length - 1]).url,
    });
  } else {
    img = missing(a.title, a.artist);
  }
  return el('li', {}, el('a', { href: a.url || '#', title: label, tabIndex: -1 }, img));
}

// The badge in the corner of a rated or favourite tile.
function paint(li: HTMLElement, { rating, favourite }: Album) {
  li.querySelector('.badge')?.remove();
  if (!rating && !favourite) return;
  const seen = el('span', {}, !!rating && icon('star', 11, 'star'), !!rating && String(rating), favourite && icon('heart', 11, 'fav'));
  seen.setAttribute('aria-hidden', 'true');
  const said = el('span', { className: 'sr', textContent: rating ? `Rated ${rating} of 5${favourite ? ', a favourite' : ''}` : 'A favourite' });
  li.append(el('span', { className: 'badge' }, seen, said));
}

export type Grid = ReturnType<typeof createGrid>;

export function createGrid(albums: Album[], onOpen: (a: Album) => void) {
  const grid = $<HTMLUListElement>('#grid');
  const bleed = $('#bleed');
  const tiles = new Map(albums.map(a => [a, tile(a)]));
  const albumOf = new Map([...tiles].map(([a, li]) => [li, a]));
  const tileFor = (a: Album) => tiles.get(a) as HTMLLIElement;
  for (const [a, li] of tiles) paint(li, a);
  grid.append(...tiles.values());

  /* ---------- Covers ---------- */

  // Fade covers in as they arrive. "load" doesn't bubble, so listen in the capture phase.
  function failed(img: HTMLImageElement) {
    const li = img.closest('li');
    const a = li && albumOf.get(li);
    if (!a || li.classList.contains('failed')) return;
    li.classList.add('failed');
    link(li).append(missing(a.title, a.artist));
  }
  const isImg = (t: EventTarget | null): t is HTMLImageElement => t instanceof HTMLImageElement;
  grid.addEventListener('load', e => { if (isImg(e.target)) e.target.classList.add('in'); }, true);
  grid.addEventListener('error', e => { if (isImg(e.target)) failed(e.target); }, true);
  for (const img of grid.querySelectorAll('img')) {
    if (img.complete) img.naturalWidth ? img.classList.add('in') : img.currentSrc && failed(img);
  }

  // On a phone the first row starts below the status bar. Fill the space above it with that row's
  // covers, mirrored (by the CSS), so they seem to carry on up behind the clock.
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

  /* ---------- Order ---------- */

  // The divider isn't an album, so it's kept out of the list's items for screen readers.
  const divider = el('li', { className: 'divider' });
  divider.setAttribute('role', 'none');

  // Putting all 1,101 tiles in a new order takes a phone long enough to feel stuck. So draw() puts in
  // the ones that fill the screen, and adds the rest a few at a time once those have been painted.
  // Anything that needs the whole grid calls settle() first, which adds whatever is left at once.
  let waiting: HTMLElement[] = [];
  let layFrame = 0;
  let layTimer = 0;
  function stop() {
    cancelAnimationFrame(layFrame);
    clearTimeout(layTimer);
  }
  function settle() {
    stop();
    if (waiting.length) grid.append(...waiting);
    waiting = [];
  }
  function lay(nodes: HTMLElement[]) {
    stop();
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

  // Albums left out stay in the grid, hidden, so they keep their place in the order.
  function hideAllBut(shown: Album[]) {
    const keep = new Set(shown);
    for (const [a, li] of tiles) {
      const hide = !keep.has(a);
      if (li.hidden !== hide) li.hidden = hide;
    }
  }

  /** Put every album in this order, showing only some of them, and go back to the top. */
  function draw(ordered: Album[], shown: Album[], divide: Divider | null) {
    hideAllBut(shown);
    const nodes: HTMLElement[] = ordered.map(tileFor);
    if (divide) {
      divider.textContent = divide.text;
      nodes.splice(ordered.indexOf(divide.before), 0, divider);
    }
    lay(nodes);
    drawBleed();
    toTop();
  }

  /** Show a different selection of the albums, in the order they're already in. */
  function show(shown: Album[], divide: Divider | null) {
    hideAllBut(shown);
    settle();
    divider.remove();
    if (divide) {
      divider.textContent = divide.text;
      grid.insertBefore(divider, tileFor(divide.before));
    }
    drawBleed();
    if (!rove || rove.hidden) setRove(firstTile());
  }

  function toTop() {
    setRove(firstTile());
    window.scrollTo(0, 0);
  }

  /* ---------- Size ---------- */

  let cols = 1;
  const width = () => grid.clientWidth || document.documentElement.clientWidth || 1;
  function setCols(n: number) {
    cols = n;
    drawBleed();
    grid.style.gridTemplateColumns = `repeat(${n}, minmax(0, 1fr))`;
  }

  /* ---------- Keyboard: one tab stop for the grid, arrow keys between tiles ---------- */

  let rove: HTMLLIElement | null = null;
  function setRove(li: HTMLLIElement | null) {
    if (rove === li) return;
    if (rove) link(rove).tabIndex = -1;
    rove = li;
    if (rove) link(rove).tabIndex = 0;
  }
  function focus(li: HTMLLIElement, options?: FocusOptions) {
    setRove(li);
    link(li).focus(options);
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
    if (n) focus(n);
  });

  // A click opens the card straight away, from what's in the page. Modified clicks still open the
  // album's 1001 page.
  grid.addEventListener('click', e => {
    const li = (e.target as Element).closest('a')?.closest('li');
    const a = li && albumOf.get(li);
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button) return;
    e.preventDefault();
    onOpen(a);
  });

  return {
    draw, show, toTop, width, setCols,
    /** Redraw an album's badge after its rating changes. */
    repaint: (a: Album) => paint(tileFor(a), a),
    /** The next shown album in a direction, or null at the end. */
    next(a: Album, dir: 1 | -1) {
      settle();
      const li = step(tileFor(a), dir);
      return li ? albumOf.get(li) ?? null : null;
    },
    isShown: (a: Album) => !tileFor(a).hidden,
    /** Make an album's tile the grid's tab stop. */
    mark: (a: Album) => setRove(tileFor(a)),
    focus(a: Album, options?: FocusOptions) {
      settle();
      focus(tileFor(a), options);
    },
    /** Focus the first tile. False if there isn't one. */
    focusFirst() {
      const li = firstTile();
      if (li) focus(li);
      return !!li;
    },
    /** Focus the tab stop. False if there are no tiles. */
    focusCurrent() {
      const li = rove || firstTile();
      if (li) focus(li);
      return !!li;
    },
    /** The cover a tile is showing, which the browser already has. */
    coverOf(a: Album) {
      const img = tileFor(a).querySelector('img');
      return (img && (img.currentSrc || img.getAttribute('src'))) || null;
    },
  };
}
