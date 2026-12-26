// An app on the home screen can be resumed days later without loading the page again, so coming back to
// it (or to a tab) fetches the ratings and the sign-in again.
import { ALBUMS_EDGE_TTL } from '../../src/api';
import { type Album, fetchRows, toRating } from './albums';
import { refresh, saving } from './ratings';

const EDGE_TTL = ALBUMS_EDGE_TTL * 1000;

/** `loadedAt` is when the albums were asked for. */
export function keepFresh(albums: Album[], loadedAt: number, loadMe: () => Promise<void>) {
  const byId = new Map(albums.map(a => [a.id, a]));
  let refreshing = false;
  document.addEventListener('visibilitychange', async () => {
    if (document.visibilityState !== 'visible' || refreshing || Date.now() - loadedAt < EDGE_TTL) return;
    refreshing = true;
    const asked = Date.now();
    try {
      const [fresh] = await Promise.all([fetchRows(), loadMe()]);
      loadedAt = asked;
      // The weekly sync added or removed albums: load the page again (the URL keeps the view).
      if ((fresh.length !== albums.length || fresh.some(r => !byId.has(r.id))) && !saving()) {
        location.reload();
        return;
      }
      refresh(fresh.flatMap(r => {
        const a = byId.get(r.id);
        return a ? [[a, toRating(r)] as const] : [];
      }), asked - EDGE_TTL);
    } catch (err) {
      console.warn("Couldn't refresh the ratings; keeping what's here.", err);
    } finally {
      refreshing = false;
    }
  });
}
