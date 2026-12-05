import { defineConfig } from 'drizzle-kit';

// `npm run db:generate` writes SQL migrations to ./migrations, which wrangler applies to D1.
export default defineConfig({
  dialect: 'sqlite',
  schema: './src/schema.ts',
  out: './migrations',
});
