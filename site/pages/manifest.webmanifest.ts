// Built to /manifest.webmanifest: lets the site be added to a phone's home screen as an app.
import { name } from '../name';

export const GET = () => new Response(JSON.stringify({
  id: '/',
  name,
  short_name: name,
  start_url: '/',
  scope: '/',
  display: 'standalone',
  background_color: '#0e0e0f',
  theme_color: '#262628',
  icons: [
    { src: '/icons/icon-192.png', sizes: '192x192', type: 'image/png' },
    { src: '/icons/icon-512.png', sizes: '512x512', type: 'image/png' },
  ],
}));
