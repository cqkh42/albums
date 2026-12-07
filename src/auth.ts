import type { Context } from 'hono';
import { getCookie } from 'hono/cookie';
import { createMiddleware } from 'hono/factory';
import { HTTPException } from 'hono/http-exception';
import { createRemoteJWKSet, jwtVerify } from 'jose';
import type { AppEnv, Bindings } from './env';

/*
 * Cloudflare Access protects only /login and /api/admin/*. Everything else, including the read API,
 * is public. Access sends the signed-in user's token as the Cf-Access-Jwt-Assertion header on the
 * protected paths and, in the browser, as the CF_Authorization cookie on every path of the site.
 * The Worker verifies that token itself and checks the email against ALLOWED_EMAILS, so a write never
 * relies on the Access policy alone.
 */

type AccessConfig = { issuer: string; audience: string };

const jwks = new Map<string, ReturnType<typeof createRemoteJWKSet>>();

function keysFor(issuer: string) {
  let set = jwks.get(issuer);
  if (!set) {
    set = createRemoteJWKSet(new URL('/cdn-cgi/access/certs', issuer));
    jwks.set(issuer, set);
  }
  return set;
}

/** The Access settings, or null until both the team domain and the AUD tag are set. */
export function accessConfig(env: Bindings): AccessConfig | null {
  const issuer = env.ACCESS_TEAM_DOMAIN?.replace(/\/+$/, '');
  const audience = env.ACCESS_AUD;
  return issuer && audience ? { issuer, audience } : null;
}

function allowedEmails(env: Bindings): Set<string> {
  return new Set(
    (env.ALLOWED_EMAILS ?? '')
      .split(',')
      .map((e) => e.trim().toLowerCase())
      .filter(Boolean),
  );
}

/** The signed-in Access user's email, or undefined without a valid token for an allowed email. */
export async function accessUser(c: Context<AppEnv>): Promise<string | undefined> {
  const config = accessConfig(c.env);
  if (!config) return undefined;
  const token = c.req.header('Cf-Access-Jwt-Assertion') || getCookie(c, 'CF_Authorization');
  if (!token) return undefined;
  try {
    const { payload } = await jwtVerify(token, keysFor(config.issuer), {
      issuer: config.issuer,
      audience: config.audience,
      algorithms: ['RS256'],
    });
    const email = typeof payload.email === 'string' ? payload.email.toLowerCase() : undefined;
    return email && allowedEmails(c.env).has(email) ? email : undefined;
  } catch {
    return undefined;
  }
}

/**
 * Local development only: ALLOW_UNAUTHENTICATED_WRITES=true opens writes, but only while Access is not
 * configured and only for requests to localhost, so the flag can't open writes on a deployed Worker.
 */
export function devWrites(c: Context<AppEnv>): boolean {
  if (accessConfig(c.env) || c.env.ALLOW_UNAUTHENTICATED_WRITES !== 'true') return false;
  const host = new URL(c.req.url).hostname;
  return host === 'localhost' || host === '127.0.0.1' || host === '[::1]';
}

/** Guards /api/admin/*: a valid Access token for an allowed email, or the local development override. */
export const requireAccess = createMiddleware<AppEnv>(async (c, next) => {
  if (devWrites(c)) {
    c.set('user', 'local-dev');
    return next();
  }
  if (!accessConfig(c.env)) {
    throw new HTTPException(403, { message: 'Writes are disabled until Cloudflare Access is configured' });
  }
  const user = await accessUser(c);
  if (!user) throw new HTTPException(401, { message: 'Sign in to rate albums' });
  c.set('user', user);
  return next();
});
