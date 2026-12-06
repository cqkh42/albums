import type { Context } from 'hono';
import { getCookie } from 'hono/cookie';
import { createMiddleware } from 'hono/factory';
import { HTTPException } from 'hono/http-exception';
import { createRemoteJWKSet, jwtVerify } from 'jose';
import type { AppEnv } from './env';

/*
 * Cloudflare Access protects only /login and /api/admin/*. Everything else, including the read API,
 * is public. Access sends the signed-in user's token as the Cf-Access-Jwt-Assertion header on the
 * protected paths and, in the browser, as the CF_Authorization cookie on every path of the site.
 * The Worker verifies that token itself, so a write never relies on Access alone.
 */

const jwks = new Map<string, ReturnType<typeof createRemoteJWKSet>>();

function keysFor(issuer: string) {
  let set = jwks.get(issuer);
  if (!set) {
    set = createRemoteJWKSet(new URL('/cdn-cgi/access/certs', issuer));
    jwks.set(issuer, set);
  }
  return set;
}

export function accessConfigured(c: Context<AppEnv>) {
  return Boolean(c.env.ACCESS_TEAM_DOMAIN && c.env.ACCESS_AUD);
}

/** The email of the signed-in Access user, or undefined if there is no valid token. */
export async function accessUser(c: Context<AppEnv>): Promise<string | undefined> {
  if (!accessConfigured(c)) return undefined;
  const token = c.req.header('Cf-Access-Jwt-Assertion') || getCookie(c, 'CF_Authorization');
  if (!token) return undefined;
  try {
    const issuer = c.env.ACCESS_TEAM_DOMAIN!.replace(/\/+$/, '');
    const { payload } = await jwtVerify(token, keysFor(issuer), { issuer, audience: c.env.ACCESS_AUD });
    return typeof payload.email === 'string' ? payload.email : 'unknown';
  } catch {
    return undefined;
  }
}

/** True for local development with ALLOW_UNAUTHENTICATED_WRITES=true and Access not configured. */
export function devWrites(c: Context<AppEnv>) {
  return !accessConfigured(c) && c.env.ALLOW_UNAUTHENTICATED_WRITES === 'true';
}

/** Guards /api/admin/*: a valid Access token, or the local development override. */
export const requireAccess = createMiddleware<AppEnv>(async (c, next) => {
  if (devWrites(c)) return next();
  if (!accessConfigured(c)) {
    throw new HTTPException(403, { message: 'Writes are disabled until Cloudflare Access is configured' });
  }
  const user = await accessUser(c);
  if (!user) throw new HTTPException(401, { message: 'Sign in to rate albums' });
  c.set('user', user);
  return next();
});
