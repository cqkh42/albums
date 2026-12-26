// The built page, straight from _site/, with a stand-in for the Worker's API: 300 made-up albums, and
// ratings that save. Every request is answered here, so the tests need no server or network.
import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { test as base, expect, type Page } from '@playwright/test';
import type { AlbumRow, Me, RatingRow } from '../src/api';

const COVER = '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300"><rect width="300" height="300" fill="#456"/></svg>';

const makeAlbums = () => Array.from({ length: 300 }, (_, i): AlbumRow => ({
  id: i + 1,
  spotifyId: `sp${i + 1}`,
  title: `Album ${String(i + 1).padStart(3, '0')}`,
  artist: `${i % 3 ? '' : 'The '}Artist ${String((i * 7) % 100).padStart(2, '0')}`,
  year: 1950 + ((i * 13) % 70),
  covers: [{ url: `https://i.scdn.co/image/${i}`, width: 300, height: 300 }],
  url: `https://1001albumsgenerator.com/albums/x/album-${i + 1}`,
  wikipediaUrl: null,
  durationMs: 1_800_000 + i * 1000,
  // The first ten are rated: 5, 4, 3, 2, 1, 5, 4, …
  rating: i < 10 ? 5 - (i % 5) : null,
  favourite: i === 0,
  ratedAt: i < 10 ? '2026-01-02T03:04:05.000Z' : null,
}));

class Api {
  albums = makeAlbums();
  /** Every write received, as "PUT 11 {...}". */
  writes: string[] = [];
  /** Answer reads or writes with this status instead. */
  readStatus = 200;
  writeStatus = 200;
  /** Hold writes back until release(). */
  release = () => {};
  private held = Promise.resolve();
  hold() { this.held = new Promise(done => { this.release = done; }); }

  async serve(page: Page) {
    await page.route('**/*', r => {
      const { pathname } = new URL(r.request().url());
      const path = fileURLToPath(new URL(`../_site${pathname === '/' ? '/index.html' : pathname}`, import.meta.url));
      return existsSync(path) ? r.fulfill({ path }) : r.fulfill({ status: 404 });
    });
    await page.route('https://i.scdn.co/**', r => r.fulfill({ contentType: 'image/svg+xml', body: COVER }));
    await page.route('**/api/me', r => r.fulfill({ json: { user: 'me@example.com', canWrite: true, loginUrl: '/login' } satisfies Me }));
    await page.route('**/api/albums', r => r.fulfill({ status: this.readStatus, json: this.readStatus === 200 ? this.albums : {} }));
    await page.route('**/api/admin/ratings/*', async r => {
      const id = Number(r.request().url().split('/').pop());
      const body = r.request().postDataJSON();
      this.writes.push([r.request().method(), id, ...(body ? [JSON.stringify(body)] : [])].join(' '));
      await this.held;
      if (this.writeStatus !== 200) return r.fulfill({ status: this.writeStatus, json: { error: 'The database is away' } });
      const a = this.albums[id - 1];
      if (body) Object.assign(a, body, body.rating && { ratedAt: new Date().toISOString() });
      else Object.assign(a, { rating: null, ratedAt: null });
      return r.fulfill({ json: { rating: a.rating, favourite: a.favourite, ratedAt: a.ratedAt } satisfies RatingRow });
    });
  }
}

export const test = base.extend<{ api: Api }>({
  api: [async ({ page }, use) => {
    const api = new Api();
    await api.serve(page);
    const errors: Error[] = [];
    page.on('pageerror', e => errors.push(e));
    await use(api);
    expect(errors).toEqual([]);
  }, { auto: true }],
});
export { expect };

/** The grid's albums that are showing, in order. */
export const tiles = (page: Page) => page.locator('#grid > li:not([hidden]):not(.divider) > a');
export const card = (page: Page) => page.locator('#card');
