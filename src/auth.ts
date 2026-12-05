import { createMiddleware } from 'hono/factory';
import { HTTPException } from 'hono/http-exception';
import { createRemoteJWKSet, jwtVerify } from 'jose';
import type { AppEnv } from './env';

const jwks = new Map<string, ReturnType<typeof createRemoteJWKSet>>();

function keysFor(teamDomain: string) {
  let set = jwks.get(teamDomain);
  if (!set) {
    set = createRemoteJWKSet(new URL('/cdn-cgi/access/certs', teamDomain));
    jwks.set(teamDomain, set);
  }
  return set;
}

/**
 * Checks the Cloudflare Access JWT on every /api request.
 *
 * Once ACCESS_TEAM_DOMAIN and ACCESS_AUD are set, every request needs a valid token for that
 * application, so the API is safe even if someone reaches the Worker around Access (for example
 * on its workers.dev URL).
 * Until they are set, reads stay open (1001 ratings are public anyway) and every write is refused,
 * so nobody can change ratings before Access is switched on. For local development,
 * ALLOW_UNAUTHENTICATED_WRITES=true in .dev.vars lets writes through.
 */
export const requireAccess = createMiddleware<AppEnv>(async (c, next) => {
  const { ACCESS_TEAM_DOMAIN: team, ACCESS_AUD: aud } = c.env;

  if (!team || !aud) {
    const write = !['GET', 'HEAD', 'OPTIONS'].includes(c.req.method);
    if (write && c.env.ALLOW_UNAUTHENTICATED_WRITES !== 'true') {
      throw new HTTPException(403, { message: 'Writes are disabled until Cloudflare Access is configured' });
    }
    return next();
  }

  const token = c.req.header('Cf-Access-Jwt-Assertion');
  if (!token) throw new HTTPException(401, { message: 'Missing Cloudflare Access token' });
  try {
    const issuer = team.replace(/\/+$/, '');
    const { payload } = await jwtVerify(token, keysFor(issuer), { issuer, audience: aud });
    c.set('user', typeof payload.email === 'string' ? payload.email : undefined);
  } catch {
    throw new HTTPException(401, { message: 'Invalid Cloudflare Access token' });
  }
  return next();
});
