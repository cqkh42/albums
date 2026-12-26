import { defineConfig, devices } from '@playwright/test';

// The built page (npm run build first), served by e2e/api.ts with a stand-in API. Chromium only, so what's
// particular to iOS Safari (its keyboard, the status bar) still needs trying on a phone.
export default defineConfig({
  testDir: 'e2e',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  timeout: 15_000,
  use: { baseURL: 'https://albums.test' },
  projects: [
    { name: 'phone', use: { ...devices['iPhone 14'], defaultBrowserType: 'chromium' } },
    { name: 'desktop', use: { ...devices['Desktop Chrome'] } },
  ],
});
