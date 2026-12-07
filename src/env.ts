export type Bindings = {
  DB: D1Database;
  ASSETS: Fetcher;
  /** e.g. https://<team>.cloudflareaccess.com. With ACCESS_AUD, turns on the Access JWT check. */
  ACCESS_TEAM_DOMAIN?: string;
  /** The Access application's Audience (AUD) tag. */
  ACCESS_AUD?: string;
  /** Local development only (honoured on localhost alone): allow writes while Access is not configured. */
  ALLOW_UNAUTHENTICATED_WRITES?: string;
};

export type AppEnv = { Bindings: Bindings; Variables: { user: string } };
