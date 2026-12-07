// The album grid: shuffle, sort and zoom the pre-rendered tiles, and the rating card.
(() => {
  const grid = document.getElementById('grid');
  const sort = document.getElementById('sort');
  const order = document.getElementById('order');
  const zoom = document.getElementById('zoom');
  const header = document.querySelector('header');
  const tiles = [...grid.children];
  const collator = new Intl.Collator(undefined, { sensitivity: 'base', numeric: true });
  // Ignore leading punctuation ("...And Justice For All") and, for artists, a leading "The ".
  const key = (li, k) => {
    const v = li.dataset[k].replace(/^[^\p{L}\p{N}]+/u, '');
    return k === 'artist' ? v.replace(/^the\s+/i, '') : v;
  };
  let ascending = true;

  // Fade covers in as they arrive. "load" doesn't bubble, so listen in the capture phase.
  grid.addEventListener('load', e => e.target.tagName === 'IMG' && e.target.classList.add('in'), true);
  grid.addEventListener('error', e => e.target.tagName === 'IMG' && e.target.classList.add('failed'), true);
  grid.querySelectorAll('img').forEach(img => img.complete && img.naturalWidth && img.classList.add('in'));

  const icon = {
    up: '<svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 13V3M4 7l4-4 4 4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    down: '<svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 3v10M4 9l4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    shuffle: '<svg width="15" height="15" viewBox="0 0 16 16" aria-hidden="true"><path d="M2 4.5h2.5c3.5 0 3.5 7 7 7H14M2 11.5h2.5c1.4 0 2.2-1.1 2.8-2.4M8.7 6.9c.6-1.3 1.4-2.4 2.8-2.4H14M12 2.5l2 2-2 2M12 9.5l2 2-2 2" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  };
  // The order labels read naturally for each sort.
  const words = { artist: ['A–Z', 'Z–A'], name: ['A–Z', 'Z–A'], year: ['Oldest', 'Newest'], rating: ['Highest', 'Lowest'], length: ['Shortest', 'Longest'] };
  const minutes = ms => `${Math.round(ms / 60000)} min`;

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
      order.innerHTML = `<button type="button" class="shuffle" data-act="shuffle" title="Shuffle again">${icon.shuffle}<span>Shuffle</span></button>`;
      return;
    }
    const [a, d] = words[k];
    order.innerHTML =
      `<button type="button" data-act="asc" aria-pressed="${ascending}" title="${a}">${icon.up}<span>${a}</span></button>` +
      `<button type="button" data-act="desc" aria-pressed="${!ascending}" title="${d}">${icon.down}<span>${d}</span></button>`;
  }

  // When sorted by rating, a labelled row marks where the unrated albums start.
  const divider = document.createElement('li');
  divider.className = 'divider';
  function placeDivider() {
    divider.remove();
    if (sort.value !== 'rating') return;
    const shown = [...grid.children].filter(li => !li.hidden);
    const unrated = shown.filter(li => !li.dataset.rating);
    if (!unrated.length || unrated.length === shown.length) return;
    divider.textContent = `Not rated yet · ${unrated.length}`;
    grid.insertBefore(divider, unrated[0]);
  }

  function render() {
    const k = sort.value;
    grid.append(...(k === 'random' ? shuffle(tiles.slice()) : tiles.slice().sort(compare(k))));
    placeDivider();
    drawOrder();
    window.scrollTo(0, 0);
  }

  sort.addEventListener('change', render);
  order.addEventListener('click', e => {
    const act = e.target.closest('button')?.dataset.act;
    if (!act) return;
    if (act !== 'shuffle') {
      if (ascending === (act === 'asc')) return;
      ascending = act === 'asc';
    }
    render();
    order.querySelector(`[data-act="${act}"]`)?.focus();
  });

  // The slider moves in whole columns: each notch is one column fewer, so every
  // part of it changes the grid. It runs from covers ~50px wide down to one
  // across on a phone (three or more on a wide screen, where covers top out
  // near 400px). The chosen size is remembered as a cover width, so it carries
  // over sensibly when the window is rotated or resized.
  let wanted = +(localStorage.getItem('albums.zoom') || 120);
  let most = 0, fewest = 0;
  const width = () => grid.clientWidth || document.documentElement.clientWidth;
  function setCols(n) {
    grid.style.gridTemplateColumns = `repeat(${n}, minmax(0, 1fr))`;
    zoom.style.setProperty('--fill', (+zoom.max ? (zoom.value / zoom.max) * 100 : 0) + '%');
    zoom.setAttribute('aria-valuetext', `${n} across`);
  }
  function fitZoom() {
    const w = width();
    fewest = Math.max(1, Math.floor(w / 400));
    most = Math.max(fewest + 1, Math.floor(w / 50));
    zoom.min = 0; zoom.max = most - fewest; zoom.step = 1;
    const n = Math.min(most, Math.max(fewest, Math.round(w / wanted)));
    zoom.value = most - n;
    setCols(n);
  }
  fitZoom();
  addEventListener('resize', fitZoom);
  zoom.addEventListener('input', () => {
    const n = most - zoom.value;
    wanted = Math.round(width() / n);
    setCols(n);
    localStorage.setItem('albums.zoom', wanted);
  });

  // The chevron folds the controls away (remembered between visits).
  const fold = document.getElementById('fold');
  function setFolded(on) {
    header.classList.toggle('folded', on);
    fold.setAttribute('aria-expanded', String(!on));
    fold.title = fold.ariaLabel = on ? 'Show controls' : 'Hide controls';
  }
  setFolded(localStorage.getItem('albums.folded') === '1');
  fold.addEventListener('click', () => {
    const on = !header.classList.contains('folded');
    setFolded(on);
    localStorage.setItem('albums.folded', on ? '1' : '0');
  });

  const onScroll = () => header.classList.toggle('scrolled', window.scrollY > 4);
  addEventListener('scroll', onScroll, { passive: true });

  render();

  /* ---------- Ratings (from the Worker's /api; the grid works without it) ---------- */
  const filter = document.getElementById('filter');
  const dialog = document.getElementById('rate');
  const starBox = dialog.querySelector('.stars');
  const heart = dialog.querySelector('.heart');
  const note = dialog.querySelector('.d-note');
  const clearBtn = dialog.querySelector('[data-act="clear"]');
  const star = '<svg width="26" height="26" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2.8l2.8 5.8 6.3.9-4.6 4.4 1.1 6.3L12 17.2l-5.6 3 1.1-6.3-4.6-4.4 6.3-.9z" fill="currentColor"/></svg>';
  const smallStar = '<svg class="star" width="11" height="11" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2.8l2.8 5.8 6.3.9-4.6 4.4 1.1 6.3L12 17.2l-5.6 3 1.1-6.3-4.6-4.4 6.3-.9z" fill="currentColor"/></svg>';
  const smallHeart = '<svg class="fav" width="11" height="11" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 20.5s-7.5-4.6-9.3-9.2C1.4 7.9 3.6 4.5 7 4.5c2 0 3.5 1.1 5 3 1.5-1.9 3-3 5-3 3.4 0 5.6 3.4 4.3 6.8-1.8 4.6-9.3 9.2-9.3 9.2z" fill="currentColor"/></svg>';
  starBox.innerHTML = [1, 2, 3, 4, 5].map(n => `<button type="button" data-star="${n}" aria-label="${n} star${n > 1 ? 's' : ''}" title="${n}">${star}</button>`).join('');

  const bySpotify = new Map(tiles.map(li => [li.dataset.spotify, li]));
  let canWrite = false;
  let current = null; // the <li> being rated

  function paint(li) {
    li.querySelector('.badge')?.remove();
    if (!li.dataset.rating) return;
    const b = document.createElement('span');
    b.className = 'badge';
    b.innerHTML = `${smallStar}${li.dataset.rating}${li.dataset.fav ? smallHeart : ''}`;
    li.append(b);
  }

  function applyFilter() {
    const f = filter.value;
    for (const li of tiles) {
      li.hidden = f === 'rated' ? !li.dataset.rating : f === 'unrated' ? !!li.dataset.rating : f === 'favourite' ? !li.dataset.fav : false;
    }
    placeDivider();
  }

  function setLocal(li, r) {
    if (r && r.rating) {
      li.dataset.rating = r.rating;
      if (r.favourite) li.dataset.fav = '1'; else delete li.dataset.fav;
    } else {
      delete li.dataset.rating; delete li.dataset.fav;
    }
    paint(li);
  }

  function drawDialog() {
    const li = current, r = +li.dataset.rating || 0;
    starBox.querySelectorAll('button').forEach(b => {
      const n = +b.dataset.star;
      b.classList.toggle('on', n <= r);
      b.setAttribute('aria-pressed', String(n === r));
      b.disabled = !canWrite;
      b.tabIndex = canWrite ? 0 : -1;
    });
    heart.setAttribute('aria-pressed', String(!!li.dataset.fav));
    heart.disabled = !canWrite || !r;
    heart.hidden = !canWrite && !li.dataset.fav; // visitors only see the heart on favourites
    heart.title = r ? 'Favourite' : 'Rate it first to favourite it';
    clearBtn.hidden = !canWrite || !r;
  }

  function openDialog(li) {
    current = li;
    const img = li.querySelector('img');
    const cover = dialog.querySelector('.d-cover');
    cover.src = img ? (img.currentSrc || img.src) : '';
    cover.hidden = !img;
    if (img) {
      // Swap in the largest cover once it loads.
      const big = img.srcset.split(',').map(s => s.trim().split(' ')).sort((a, b) => parseInt(b[1]) - parseInt(a[1]))[0];
      if (big) { const pre = new Image(); pre.onload = () => current === li && (cover.src = big[0]); pre.src = big[0]; }
    }
    dialog.querySelector('.d-title').textContent = li.dataset.name;
    dialog.querySelector('.d-meta').textContent =
      [li.dataset.artist, li.dataset.year, li.dataset.duration && minutes(+li.dataset.duration)].filter(Boolean).join(' · ');
    dialog.querySelector('.d-link').href = li.querySelector('a').href;
    // The 1001 data has the article for albums the project has generated; search for the rest.
    dialog.querySelector('.wiki').href = li.dataset.wiki ||
      `https://en.wikipedia.org/w/index.php?search=${encodeURIComponent(`${li.dataset.name} ${li.dataset.artist} album`)}`;
    // open.spotify.com links hand off to the Spotify app on phones.
    const spotify = dialog.querySelector('.spotify');
    spotify.hidden = !li.dataset.spotify;
    spotify.href = li.dataset.spotify ? `https://open.spotify.com/album/${encodeURIComponent(li.dataset.spotify)}` : '#';
    note.textContent = !canWrite && !li.dataset.rating ? 'Not rated yet.' : '';
    drawDialog();
    dialog.showModal();
    dialog.focus();
  }

  async function save(li, body) {
    const before = { rating: +li.dataset.rating || 0, favourite: !!li.dataset.fav };
    setLocal(li, body ? { rating: body.rating, favourite: body.favourite ?? before.favourite } : null);
    if (current === li) drawDialog();
    note.textContent = '';
    try {
      const res = await fetch(`/api/admin/ratings/${li.dataset.id}`, body
        ? { method: 'PUT', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) }
        : { method: 'DELETE' });
      if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || res.statusText);
      if (body) setLocal(li, await res.json());
    } catch (err) {
      setLocal(li, before);
      // An expired Access session answers with a redirect to the sign-in page, which fetch can't follow.
      note.textContent = err instanceof TypeError
        ? "Couldn't save. Your sign-in may have expired: reload the page and sign in again."
        : `Couldn't save: ${err.message}`;
    }
    if (current === li) drawDialog();
    if (filter.value !== 'all') applyFilter(); else placeDivider();
  }

  starBox.addEventListener('click', e => {
    const n = +e.target.closest('button')?.dataset.star;
    if (n && current && n !== +current.dataset.rating) save(current, { rating: n });
  });
  starBox.addEventListener('mouseover', e => {
    const n = +e.target.closest('button')?.dataset.star || 0;
    starBox.querySelectorAll('button').forEach(b => b.classList.toggle('hover', +b.dataset.star <= n));
  });
  dialog.addEventListener('click', e => {
    if (e.target === dialog) return dialog.close(); // backdrop
    const act = e.target.closest('[data-act]')?.dataset.act;
    if (act === 'close') dialog.close();
    if (act === 'fav' && current?.dataset.rating) save(current, { rating: +current.dataset.rating, favourite: !current.dataset.fav });
    if (act === 'clear' && current) save(current, null);
  });
  dialog.addEventListener('close', () => { current?.querySelector('a')?.focus(); current = null; });
  filter.addEventListener('change', () => { applyFilter(); window.scrollTo(0, 0); });

  function drawAccount(me) {
    const box = document.getElementById('account');
    const link = (href, text) => { const a = document.createElement('a'); a.href = href; a.textContent = text; return a; };
    box.replaceChildren();
    if (me.user && me.logoutUrl) box.append(link(me.logoutUrl, 'Sign out'));
    else if (!me.canWrite && me.loginUrl) box.append(link(me.loginUrl, 'Sign in'));
    box.hidden = !box.childElementCount;
  }

  async function loadRatings() {
    if (location.protocol === 'file:') return;
    try {
      const [albums, me] = await Promise.all(['/api/albums', '/api/me'].map(u =>
        fetch(u, { headers: { accept: 'application/json' } }).then(r => (r.ok ? r.json() : Promise.reject(r.status)))));
      canWrite = !!me.canWrite;
      drawAccount(me);
      for (const a of albums) {
        const li = bySpotify.get(a.spotifyId);
        if (!li) continue;
        li.dataset.id = a.id;
        if (a.wikipediaUrl) li.dataset.wiki = a.wikipediaUrl; // the card's Wikipedia button uses it
        if (a.durationMs) li.dataset.duration = a.durationMs;
        setLocal(li, a);
      }
    } catch {
      return; // No API (e.g. a static preview): leave the plain grid.
    }
    sort.add(new Option('My rating', 'rating'));
    if (tiles.some(li => li.dataset.duration)) sort.add(new Option('Length', 'length'));
    document.querySelector('.filter').hidden = false;
    // With ratings, a click opens the rating card; the 1001 link moves into it.
    grid.addEventListener('click', e => {
      const li = e.target.closest('li');
      if (!li?.dataset.id || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
      e.preventDefault();
      openDialog(li);
    });
  }
  loadRatings();
})();
