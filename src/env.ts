export type Bindings = {
  DB: D1Database;
  ASSETS: Fetcher;
  /** Daily ratings backups (see backup.ts). */
  BACKUPS: R2Bucket;
  /** e.g. https://<team>.cloudflareaccess.com. With ACCESS_AUD, turns on the Access JWT check. */
  ACCESS_TEAM_DOMAIN?: string;
  /** The Access application's Audience (AUD) tag. */
  ACCESS_AUD?: string;
  /**
   * Comma-separated emails allowed to rate, set as a Worker secret (`wrangler secret put ALLOWED_EMAILS`)
   * so the address stays out of the repository. Unset means nobody can rate.
   */
  ALLOWED_EMAILS?: string;
  /** Local development only (honoured on localhost alone): allow writes while Access is not configured. */
  ALLOW_UNAUTHENTICATED_WRITES?: string;
};

export type AppEnv = { Bindings: Bindings; Variables: { user: string } };
