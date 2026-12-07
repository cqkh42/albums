import { createExecutionContext, env, waitOnExecutionContext } from 'cloudflare:test';
import { exportJWK, generateKeyPair, type JWK, SignJWT } from 'jose';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { backupRatings } from '../src/backup';
import worker, { app } from '../src/index';

const ISS = 'https://test.cloudflareaccess.com';
let privateKey: CryptoKey;
let jwks: { keys: JWK[] };

beforeAll(async () => {
  const pair = await generateKeyPair('RS256');
  privateKey = pair.privateKey;
  jwks = { keys: [{ ...(await exportJWK(pair.publicKey)), kid: 'k1', alg: 'RS256' }] };
  await env.DB.batch([
    env.DB.prepare("INSERT INTO albums (id, spotify_id, title, artist, apple_music_url) VALUES (1, 'sp1', 'Blue', 'Joni Mitchell', 'https://music.apple.com/x')"),
    env.DB.prepare("INSERT INTO albums (id, spotify_id, title, artist) VALUES (2, 'sp2', 'Hejira', 'Joni Mitchell')"),
    env.DB.prepare("INSERT INTO album_lists (album_id, list_id) SELECT id, (SELECT id FROM lists WHERE slug = '1001albums') FROM albums"),
  ]);
});

// jose fetches the team's JWKS; answer it locally instead of calling Cloudflare.
const realFetch = globalThis.fetch;
vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
  const url = new Request(input as RequestInfo).url;
  if (url === `${ISS}/cdn-cgi/access/certs`) return Response.json(jwks);
  return realFetch(input as RequestInfo, init);
});
afterEach(() => vi.clearAllMocks());

const token = (claims: Record<string, unknown> = { email: 'Jack@Example.com' }, aud = 'test-aud', alg = 'RS256') =>
  new SignJWT(claims)
    .setProtectedHeader({ alg, kid: 'k1' })
    .setIssuer(ISS)
    .setAudience(aud)
    .setIssuedAt()
    .setExpirationTime('5m')
    .sign(privateKey);

/** A request through the app, waiting for its background work (cache writes) to finish. */
async function call(path: string, init: RequestInit = {}, bindings: object = env) {
  const ctx = createExecutionContext();
  const res = await app.request(path, init, bindings, ctx);
  await waitOnExecutionContext(ctx);
  return res;
}

const auth = async () => ({ 'Cf-Access-Jwt-Assertion': await token() });

const put = (id: string, body: unknown, headers: Record<string, string> = {}) =>
  call(`/api/admin/ratings/${id}`, {
    method: 'PUT',
    headers: { 'content-type': 'application/json', ...headers },
    body: JSON.stringify(body),
  });

beforeEach(async () => {
  await env.DB.prepare('DELETE FROM ratings').run();
  await caches.default.delete('http://localhost/api/albums?list=1001albums');
});

describe('auth on /api/admin', () => {
  it('rejects a write with no token', async () => {
    expect((await put('1', { rating: 4 })).status).toBe(401);
  });
  it('rejects a garbage token and a token for another audience', async () => {
    expect((await put('1', { rating: 4 }, { 'Cf-Access-Jwt-Assertion': 'a.b.c' })).status).toBe(401);
    const other = await token(undefined, 'someone-else');
    expect((await put('1', { rating: 4 }, { 'Cf-Access-Jwt-Assertion': other })).status).toBe(401);
  });
  it('accepts a valid token for an allowed email in the header or the CF_Authorization cookie', async () => {
    const t = await token();
    expect((await put('1', { rating: 4 }, { 'Cf-Access-Jwt-Assertion': t })).status).toBe(200);
    expect((await put('1', { rating: 5 }, { cookie: `CF_Authorization=${t}` })).status).toBe(200);
  });
  it('rejects a valid token for an email that is not allowed, or with no email', async () => {
    const stranger = await token({ email: 'mallory@evil.test' });
    expect((await put('1', { rating: 4 }, { 'Cf-Access-Jwt-Assertion': stranger })).status).toBe(401);
    const service = await token({ common_name: 'service-token' });
    expect((await put('1', { rating: 4 }, { 'Cf-Access-Jwt-Assertion': service })).status).toBe(401);
  });
  it('lets nobody write when ALLOWED_EMAILS is unset', async () => {
    const res = await call('/api/admin/ratings/1', { method: 'DELETE', headers: await auth() }, { ...env, ALLOWED_EMAILS: undefined });
    expect(res.status).toBe(401);
  });
  it('refuses writes when Access is not configured, even with a token', async () => {
    const res = await call('/api/admin/ratings/1', { method: 'DELETE', headers: await auth() }, { ...env, ACCESS_AUD: '' });
    expect(res.status).toBe(403);
  });
  it('honours ALLOW_UNAUTHENTICATED_WRITES only on localhost with Access unset', async () => {
    const dev = { ...env, ACCESS_AUD: '', ALLOW_UNAUTHENTICATED_WRITES: 'true' };
    const del = { method: 'DELETE' };
    expect((await call('http://localhost/api/admin/ratings/1', del, dev)).status).toBe(204);
    expect((await call('https://preview.example.workers.dev/api/admin/ratings/1', del, dev)).status).toBe(403);
    expect((await call('http://localhost/api/admin/ratings/1', del, { ...env, ALLOW_UNAUTHENTICATED_WRITES: 'true' })).status).toBe(401);
  });
  it('reports who is signed in on /api/me, without a sign-out link', async () => {
    const me = await (await call('/api/me', { headers: await auth() })).json();
    expect(me).toEqual({ user: 'jack@example.com', canWrite: true, loginUrl: '/login' });
    const visitor = await (await call('/api/me')).json();
    expect(visitor).toEqual({ user: null, canWrite: false, loginUrl: '/login' });
  });
});

describe('PUT /api/admin/ratings/:albumId', () => {
  it.each([[{ rating: 3.5 }], [{ rating: '3' }], [{ rating: 0 }], [{ rating: 6 }], [{ rating: 3, extra: 1 }], [{}], [{ favourite: 'yes' }]])(
    'rejects %j with 400',
    async (body) => {
      expect((await put('1', body, await auth())).status).toBe(400);
    },
  );
  it.each(['0', '-1', 'abc', '1e3', '0x10', '01', '%201', '99999999999999999999'])('rejects album id %s with 400', async (id) => {
    expect((await put(id, { rating: 3 }, await auth())).status).toBe(400);
  });
  it('404s for an unknown album', async () => {
    expect((await put('424242', { rating: 3 }, await auth())).status).toBe(404);
    expect((await put('424242', { favourite: true }, await auth())).status).toBe(404);
  });
  it('keeps favourite and rated_at when only re-sending the same rating', async () => {
    const h = await auth();
    const first = await (await put('1', { rating: 2, favourite: true }, h)).json<{ ratedAt: string }>();
    const again = await (await put('1', { rating: 2 }, h)).json<{ ratedAt: string; favourite: boolean }>();
    expect(again).toMatchObject({ favourite: true, ratedAt: first.ratedAt });
  });
  it('sets favourite alone on a rated album, keeping the stars and the date', async () => {
    const h = await auth();
    const first = await (await put('1', { rating: 4 }, h)).json<{ ratedAt: string }>();
    const fav = await put('1', { favourite: true }, h);
    expect(fav.status).toBe(200);
    expect(await fav.json()).toMatchObject({ rating: 4, favourite: true, ratedAt: first.ratedAt });
  });
  it('refuses favourite alone on an unrated album', async () => {
    const res = await put('2', { favourite: true }, await auth());
    expect(res.status).toBe(400);
    expect(await env.DB.prepare('SELECT count(*) AS n FROM ratings').first('n')).toBe(0);
  });
});

describe('GET /api/albums', () => {
  it('lists the albums with ratings, without Apple Music links', async () => {
    await put('1', { rating: 5 }, await auth());
    const res = await call('/api/albums');
    expect(res.status).toBe(200);
    const rows = await res.json<Record<string, unknown>[]>();
    expect(rows.map((r) => [r.id, r.rating])).toEqual([[1, 5], [2, null]]);
    expect(rows[0]).not.toHaveProperty('appleMusicUrl');
  });
  it('404s for an unknown list', async () => {
    expect((await call('/api/albums?list=nope')).status).toBe(404);
  });
  it('serves a cached copy until a write clears it', async () => {
    await call('/api/albums');
    await env.DB.prepare('INSERT INTO ratings (album_id, rating) VALUES (2, 3)').run(); // behind the API's back
    const stale = await (await call('/api/albums')).json<{ id: number; rating: number | null }[]>();
    expect(stale.find((r) => r.id === 2)?.rating).toBeNull();
    await put('1', { rating: 1 }, await auth());
    const fresh = await (await call('/api/albums')).json<{ id: number; rating: number | null }[]>();
    expect(fresh.find((r) => r.id === 2)?.rating).toBe(3);
  });
});

describe('the rest of the Worker', () => {
  it('sends security headers on API responses', async () => {
    const res = await call('/api/me');
    expect(res.headers.get('x-content-type-options')).toBe('nosniff');
    expect(res.headers.get('content-security-policy')).toContain("default-src 'none'");
  });
  it('escapes the host on the /login fallback page', async () => {
    const res = await call('/login');
    expect(res.status).toBe(403);
    expect(await res.text()).toContain('<code>localhost/login</code>');
  });
  it('404s unknown API paths, including the retired /api/ratings', async () => {
    expect((await call('/api/ratings')).status).toBe(404);
    expect((await call('/api/nope')).status).toBe(404);
  });
  it('backs up ratings to R2 on the cron trigger', async () => {
    await put('1', { rating: 4, favourite: true }, await auth());
    const key = await backupRatings(env, new Date('2026-12-07T03:23:00Z'));
    expect(key).toBe('ratings/2026-12-07.json');
    const saved = await (await env.BACKUPS.get(key))?.json<{ ratings: unknown[] }>();
    expect(saved?.ratings).toEqual([
      { albumId: 1, spotifyId: 'sp1', title: 'Blue', artist: 'Joni Mitchell', rating: 4, favourite: true, ratedAt: expect.any(String) },
    ]);
    expect(typeof worker.scheduled).toBe('function');
  });
});
