import { cloudflareTest, readD1Migrations } from '@cloudflare/vitest-plugin';
import { defineConfig } from 'vitest/config';

export default defineConfig(async () => {
  const migrations = await readD1Migrations('./migrations');
  return {
    plugins: [
      cloudflareTest({
        wrangler: { configPath: './wrangler.jsonc' },
        miniflare: {
          bindings: {
            TEST_MIGRATIONS: migrations,
            ACCESS_TEAM_DOMAIN: 'https://test.cloudflareaccess.com',
            ACCESS_AUD: 'test-aud',
            ALLOW_UNAUTHENTICATED_WRITES: '',
          },
        },
      }),
    ],
    test: { include: ['{test,site}/**/*.test.ts'], setupFiles: ['./test/apply-migrations.ts'] },
  };
});
