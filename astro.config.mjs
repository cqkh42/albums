import tailwindcss from '@tailwindcss/vite';
import { defineConfig } from 'astro/config';

export default defineConfig({
  srcDir: './site',
  publicDir: './site/public',
  outDir: './_site',
  build: { inlineStylesheets: 'never', assets: '_astro' },
  vite: {
    plugins: [tailwindcss()],
    esbuild: { jsx: 'automatic', jsxImportSource: 'preact' },
    build: { assetsInlineLimit: 0 },
  },
});
