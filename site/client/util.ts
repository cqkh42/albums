// Small helpers shared by the page's script and the card.

export const $ = <T extends Element = HTMLElement>(sel: string, root: ParentNode = document) =>
  root.querySelector(sel) as T;

// Storage can be switched off (Safari blocks it outright in some modes): never let it stop the page.
let storageWarned = false;
function warnStorage(err: unknown) {
  if (!storageWarned) console.warn('localStorage is unavailable; settings will not be remembered.', err);
  storageWarned = true;
}
export const store = {
  get(k: string) {
    try { return localStorage.getItem(k); } catch (err) { warnStorage(err); return null; }
  },
  set(k: string, v: string) {
    try { localStorage.setItem(k, v); } catch (err) { warnStorage(err); }
  },
};

const SVG = 'http://www.w3.org/2000/svg';
/** An <svg> that uses one of the page's sprite symbols (#i-<name>). */
export function icon(name: string, size: number, cls?: string) {
  const svg = document.createElementNS(SVG, 'svg');
  svg.setAttribute('width', String(size));
  svg.setAttribute('height', String(size));
  svg.setAttribute('aria-hidden', 'true');
  if (cls) svg.setAttribute('class', cls);
  const use = document.createElementNS(SVG, 'use');
  use.setAttribute('href', `#i-${name}`);
  svg.append(use);
  return svg;
}

export function el<K extends keyof HTMLElementTagNameMap>(
  tag: K, props: Partial<HTMLElementTagNameMap[K]> = {}, ...children: (Node | string | null | false | undefined)[]
) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c): c is Node | string => c != null && c !== false));
  return node;
}

/** Whether Alt, Ctrl or Cmd is held, so a key press belongs to the browser. Shift is left to the caller. */
export const modified = (e: KeyboardEvent | MouseEvent) => e.altKey || e.ctrlKey || e.metaKey;

/** Change the URL without loading anything. Browsers refuse when it's done too often; that never matters enough to stop. */
export function setUrl(url: string, { state = history.state, push = false }: { state?: unknown; push?: boolean } = {}) {
  try {
    if (push) history.pushState(state, '', url); else history.replaceState(state, '', url);
  } catch (err) { console.warn(err); }
}

/** Only https links on hosts we expect, whatever the API sends. */
export function safeUrl(url: unknown, hosts: string[]) {
  if (typeof url !== 'string') return null;
  let u: URL;
  try { u = new URL(url); } catch (err) { console.warn('Ignoring a malformed link', url, err); return null; }
  if (u.protocol !== 'https:' || u.username || u.password || u.port) return null;
  const ok = hosts.some(h => (h.startsWith('*.') ? u.hostname.endsWith(h.slice(1)) : u.hostname === h));
  return ok ? u.href : null;
}
export const WIKI = ['*.wikipedia.org'];

// Case- and accent-insensitive text for search: "Björk" and "bjork", "AC/DC" and "ac dc" all meet.
const special: Record<string, string> = { ø: 'o', æ: 'ae', œ: 'oe', ß: 'ss', ł: 'l', đ: 'd', ð: 'd', þ: 'th', ı: 'i' };
export const plain = (s: string) => s.toLowerCase().normalize('NFKD').replace(/\p{M}/gu, '')
  .replace(/[øæœßłđðþı]/g, c => special[c]).replace(/[^\p{L}\p{N}\s]/gu, '').replace(/\s+/g, ' ').trim();

export const minutes = (ms: number) => `${Math.round(ms / 60000)} min`;
export const longDate = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'long', year: 'numeric' });
