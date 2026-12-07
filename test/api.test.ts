import { env } from 'cloudflare:test';
import { exportJWK, generateKeyPair, SignJWT, type JWK } from 'jose';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import app from '../src/index';

const ISS = 'https://test.cloudflareaccess.com';
let privateKey: CryptoKey;
let jwks: { keys: JWK[] };

beforeAll(async () => {
  const pair = await generateKeyPair('RS256');
  privateKey = pair.privateKey;
  jwks = { keys: [{ ...(await exportJWK(pair.publicKey)), kid: 'k1', alg: 'RS256' }] };
  await env.DB.prepare("INSERT INTO albums (id, title, artist) VALUES (1, 'Blue', 'Joni Mitchell')").run();
});

// jose fetches the team's JWKS; answer it locally instead of calling Cloudflare.
const realFetch = globalThis.fetch;
vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
  const url = new Request(input as RequestInfo).url;
  if (url === `${ISS}/cdn-cgi/access/certs`) return Response.json(jwks);
  return realFetch(input as RequestInfo, init);
});
afterEach(() => vi.clearAllMocks());

const token = (claims: Record<string, unknown> = { email: 'jack@example.com' }, aud = 'test-aud') =>
  new SignJWT(claims).setProtectedHeader({ alg: 'RS256', kid: 'k1' })
    .setIssuer(ISS).setAudience(aud).setIssuedAt().setExpirationTime('5m').sign(privateKey);

const put = (id: string, body: unknown, headers: Record<string, string> = {}) =>
  app.request(`/api/admin/ratings/${id}`, {
    method: 'PUT', headers: { 'content-type': 'application/json', ...headers }, body: JSON.stringify(body),
  }, env);

describe('auth on /api/admin', () => {
  it('rejects a write with no token', async () => {
    expect((await put('1', { rating: 4 })).status).toBe(401);
  });
  it('rejects a garbage token and a token for another audience', async () => {
    expect((await put('1', { rating: 4 }, { 'Cf-Access-Jwt-Assertion': 'a.b.c' })).status).toBe(401);
    const other = await token(undefined, 'someone-else');
    expect((await put('1', { rating: 4 }, { 'Cf-Access-Jwt-Assertion': other })).status).toBe(401);
  });
  it('accepts a valid token in the header or the CF_Authorization cookie', async () => {
    const t = await token();
    expect((await put('1', { rating: 4 }, { 'Cf-Access-Jwt-Assertion': t })).status).toBe(200);
    expect((await put('1', { rating: 5 }, { cookie: `CF_Authorization=${t}` })).status).toBe(200);
  });
  it('refuses writes when Access is not configured, even with a token', async () => {
    const res = await app.request('/api/admin/ratings/1', { method: 'DELETE', headers: { 'Cf-Access-Jwt-Assertion': await token() } },
      { ...env, ACCESS_AUD: '', ALLOW_UNAUTHENTICATED_WRITES: undefined });
    expect(res.status).toBe(403);
  });
});

describe('PUT /api/admin/ratings/:albumId', () => {
  it.each([[{ rating: 3.5 }], [{ rating: '3' }], [{ rating: 0 }], [{ rating: 6 }], [{ rating: 3, extra: 1 }], [{ favourite: true }]])(
    'rejects %j with 400', async (body) => {
      expect((await put('1', body, { 'Cf-Access-Jwt-Assertion': await token() })).status).toBe(400);
    });
  it.each(['0', '-1', 'abc', '99999999999999999999'])('rejects album id %s with 400', async (id) => {
    expect((await put(id, { rating: 3 }, { 'Cf-Access-Jwt-Assertion': await token() })).status).toBe(400);
  });
  it('404s for an unknown album', async () => {
    expect((await put('424242', { rating: 3 }, { 'Cf-Access-Jwt-Assertion': await token() })).status).toBe(404);
  });
  it('keeps favourite and rated_at when only re-sending the same rating', async () => {
    const h = { 'Cf-Access-Jwt-Assertion': await token() };
    const first = await (await put('1', { rating: 2, favourite: true }, h)).json<{ ratedAt: string }>();
    const again = await (await put('1', { rating: 2 }, h)).json<{ ratedAt: string; favourite: boolean }>();
    expect(again).toMatchObject({ favourite: true, ratedAt: first.ratedAt });
  });
});
