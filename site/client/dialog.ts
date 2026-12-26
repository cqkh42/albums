// Opening and closing the album card, stepping between albums in it, and its #album/<slug> link. What's
// in the card is the Preact component in Card.tsx, which draws whatever album `current` holds.
import { h, render } from 'preact';
import type { Album } from './albums';
import { Card } from './Card';
import type { Grid } from './grid';
import { current, say } from './ratings';
import { $ } from './util';

const dialog = $<HTMLDialogElement>('#card');
const baseTitle = document.title;

export const cardIsOpen = () => dialog.open;

/** `viewUrl` gives the URL of the current view with a hash added. */
export function startCard(albums: Album[], grid: Grid, viewUrl: (hash: string) => string) {
  render(h(Card, { dialog, coverOf: grid.coverOf }), dialog);

  // Older links use the Spotify id.
  const bySpotify = new Map(albums.map(a => [a.spotifyId, a]));
  const bySlug = new Map(albums.map(a => [a.slug, a]));
  function albumIn(hash: string) {
    const m = /^#album\/(.+)$/.exec(hash);
    if (!m) return null;
    let id: string;
    try { id = decodeURIComponent(m[1]); } catch (err) { console.warn('Ignoring a malformed album link', err); return null; }
    return bySlug.get(id) || bySpotify.get(id) || null;
  }

  let closingFromHistory = false;
  let fromLink = false; // the card was opened by a link or Back/Forward, not from its tile

  // how: 'push' (a click: Back closes the card), 'replace' (stepping with ← →), or 'none' (the URL is already right).
  function open(a: Album, how: 'push' | 'replace' | 'none') {
    if (!dialog.open) fromLink = how === 'none';
    say('');
    current.value = a;
    grid.mark(a);
    document.title = `${a.title} by ${a.artist} · ${baseTitle}`;
    const url = viewUrl(`#album/${encodeURIComponent(a.slug)}`);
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
    const a = current.value;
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
    const to = a && (grid.isShown(a) ? a : grid.next(a, 1) || grid.next(a, -1));
    if (to) grid.focus(to, { preventScroll: fromLink });
  });
  addEventListener('popstate', () => {
    const a = albumIn(location.hash);
    if (a) { if (a !== current.value) open(a, 'none'); }
    else if (dialog.open) { closingFromHistory = true; dialog.close(); }
  });

  dialog.addEventListener('click', e => {
    if (e.target === dialog) dialog.close(); // backdrop
  });
  dialog.addEventListener('keydown', e => {
    if (e.defaultPrevented) return; // the card used it (Esc out of "Clear rating?")
    if ((e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    const a = current.value;
    if (!a || (e.target as Element).closest('.stars-edit')) return;
    // ← → step through the albums in the order the grid shows them, skipping hidden ones.
    const to = grid.next(a, e.key === 'ArrowRight' ? 1 : -1);
    e.preventDefault();
    if (to) open(to, 'replace');
  });

  return {
    open,
    /** Open the card a shared link points at. */
    openLinked() {
      const a = albumIn(location.hash);
      if (a) open(a, 'none');
      else if (location.hash.startsWith('#album/')) try { history.replaceState(null, '', viewUrl('')); } catch (err) { console.warn(err); }
    },
  };
}
