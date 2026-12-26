// Whether this visitor can rate, and the bar's sign-in link if not.
import type { Me } from '../../src/api';
import { getJson } from './albums';
import { canWrite, loginUrl, signInTo } from './ratings';
import { $, el } from './util';

function drawAccount(me: Me, viewUrl: (hash: string) => string) {
  const box = $('#account');
  box.replaceChildren();
  // Visitors get a way in; once signed in there's nothing to show.
  loginUrl.value = me.loginUrl;
  if (loginUrl.value && !me.canWrite) {
    // Come back to this view (sort, filter, search, open card) after signing in, not a fresh one.
    const a = el('a', { textContent: 'Sign in' });
    const aim = () => { a.href = signInTo(viewUrl(location.hash)); };
    aim();
    for (const type of ['click', 'auxclick', 'contextmenu', 'focus']) a.addEventListener(type, aim);
    box.append(a);
  }
  box.hidden = !box.childElementCount;
}

/** Ask the Worker who's visiting. `viewUrl` gives the URL of the current view with a hash added. */
export async function loadAccount(viewUrl: (hash: string) => string) {
  try {
    const me = await getJson<Me>('/api/me');
    canWrite.value = me.canWrite;
    drawAccount(me, viewUrl);
  } catch (err) {
    console.warn("Couldn't tell whether you're signed in.", err);
  }
}
