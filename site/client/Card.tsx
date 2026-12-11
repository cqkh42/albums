// The album card: the cover, title, links, the rating (stars you can set when signed in,
// read-only otherwise), and pills for the lists it's on. It draws whatever tile `current` holds; the page's script opens and closes
// the <dialog> it lives in, and handles the URL and stepping between albums.
import { useEffect, useLayoutEffect, useRef, useState } from 'preact/hooks';
import { api, canWrite, change, current, note, readLocal, version } from './ratings';
import { longDate, minutes } from './util';

const Star = ({ size, class: cls }: { size: number; class?: string }) => (
  <svg width={size} height={size} class={cls} aria-hidden="true"><use href="#i-star" /></svg>
);
const Heart = () => (
  <svg width="24" height="24" aria-hidden="true"><use href="#i-heart" /></svg>
);

const roundButton = 'grid size-10 flex-none place-items-center rounded-full transition-[background,transform] duration-[120ms] ease-out hover:bg-control active:scale-90';
const iconButton = 'grid size-10 place-items-center rounded-[10px] p-0 transition-[color,background,transform] duration-[120ms] ease-out';
const linkish = 'p-0 whitespace-nowrap text-muted underline hover:text-text';

/** The cover: the tile's own image straight away, swapped for the largest size once it loads. */
function useCover(li: HTMLLIElement) {
  const [src, setSrc] = useState<string | null>(null);
  useEffect(() => {
    const img = li.querySelector('img');
    const small = img && (img.currentSrc || img.getAttribute('src'));
    setSrc(small || null);
    const big = img?.srcset.split(',').map(s => s.trim().split(/\s+/)).filter(p => p[0])
      .sort((a, b) => Number.parseInt(b[1], 10) - Number.parseInt(a[1], 10))[0]?.[0];
    if (!big || big === small) return;
    const pre = new Image();
    pre.onload = () => setSrc(big);
    pre.src = big;
    return () => { pre.onload = null; };
  }, [li]);
  return [src, setSrc] as const;
}

/** One pill per list the album is on; a Mercury winner gets the winner's pill rather than the nominee's. */
function listPills(d: DOMStringMap) {
  const on = (d.lists || '').split(' ');
  const mercury = `Mercury Prize${d.mercury ? ` ${d.mercury}` : ''}`;
  const pills: { text: string; kind: string }[] = [];
  if (on.includes('1001albums')) pills.push({ text: '1001 Albums', kind: 'p1001' });
  if (d.winner) pills.push({ text: `${mercury} (Winner)`, kind: 'winner' });
  else if (on.includes('mercury')) pills.push({ text: `${mercury} (Nominee)`, kind: 'nominee' });
  return pills;
}

export function Card({ dialog }: { dialog: HTMLDialogElement }) {
  const li = current.value;
  return li ? <Album li={li} dialog={dialog} key={li.dataset.slug} /> : null;
}

function Album({ li, dialog }: { li: HTMLLIElement; dialog: HTMLDialogElement }) {
  version.value; // redraw when any rating changes
  const r = readLocal(li);
  const edit = canWrite.value && !!li.dataset.id;
  const d = li.dataset;
  const [cover, setCover] = useCover(li);
  const [confirming, setConfirming] = useState(false);
  const [hover, setHover] = useState(0);
  const [settled, setSettled] = useState(false);
  const focusNext = useRef<'clear' | 'cancel' | null>(null);
  const clearRef = useRef<HTMLButtonElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const starRefs = useRef<(HTMLButtonElement | null)[]>([]);

  const asking = confirming && edit && !!r.rating;
  // Kept in a ref too, so an Esc pressed before the next draw still sees it.
  const askingNow = useRef(false);
  askingNow.current = asking;
  const startConfirm = () => {
    askingNow.current = true;
    setConfirming(true);
    focusNext.current = 'cancel';
  };
  const endConfirm = (refocus: boolean) => {
    askingNow.current = false;
    setConfirming(false);
    if (refocus) focusNext.current = 'clear';
  };
  // Move focus as soon as the buttons are drawn, so it never drops to the page.
  useLayoutEffect(() => {
    if (focusNext.current === 'clear') clearRef.current?.focus();
    if (focusNext.current === 'cancel') cancelRef.current?.focus();
    focusNext.current = null;
  });
  // Esc backs out of "Clear rating?" rather than closing the card.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || !askingNow.current) return;
      e.preventDefault();
      endConfirm(true);
    };
    dialog.addEventListener('keydown', onKey);
    return () => dialog.removeEventListener('keydown', onKey);
  }, [dialog]);

  // Stars: a radio group. Arrow keys move and choose; click or Space/Enter chooses.
  const rate = (n: number) => {
    if (n && n !== r.rating) change(li, { rating: n, favourite: r.favourite, ratedAt: new Date().toISOString() });
  };
  const onStarKey = (e: KeyboardEvent, at: number) => {
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    const moves: Record<string, number> = { ArrowRight: at + 1, ArrowUp: at + 1, ArrowLeft: at - 1, ArrowDown: at - 1, Home: 1, End: 5 };
    if (!(e.key in moves)) return;
    e.preventDefault();
    const n = Math.min(5, Math.max(1, moves[e.key]));
    rate(n);
    starRefs.current[n - 1]?.focus();
  };

  const when = r.rating && r.ratedAt ? new Date(r.ratedAt) : null;
  const meta = [d.artist, d.year, d.duration && minutes(+d.duration)].filter(Boolean).join(' · ');
  const pills = listPills(d);
  const n = note.value.text ? note.value : api.value === 'failed' ? { text: "Ratings couldn't be loaded just now." } : null;

  return (
    <div class="d-root">
      {cover && <img class="d-cover" src={cover} alt="" onError={() => setCover(null)} />}
      <button type="button" class="d-close absolute top-2.5 right-2.5 grid size-8 place-items-center rounded-full bg-[rgba(14,14,15,.6)] text-white backdrop-blur-[8px] transition-colors hover:bg-[rgba(14,14,15,.85)]" aria-label="Close" onClick={() => dialog.close()}>
        <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" /></svg>
      </button>
      <div class="d-body grid gap-3.5 px-[18px] pt-4 pb-[18px]">
        <div class="flex items-center justify-between gap-3">
          <div class="min-w-0">
            <h2 class="m-0 text-[17px] leading-tight font-[650]" id="d-title">{d.name}</h2>
            <p class="mt-0.5 mb-0 text-muted">{meta}</p>
          </div>
          <div class="flex flex-none gap-1">
            {/* The 1001 data has the article for many albums; search Wikipedia for the rest. */}
            <a class={`wiki ${roundButton} text-[#f2f2f2]`} target="_blank" rel="noopener" aria-label="Wikipedia" title="Wikipedia"
              href={d.wiki || `https://en.wikipedia.org/w/index.php?search=${encodeURIComponent(`${d.name} ${d.artist} album`)}`}>
              <svg width="28" height="28" viewBox="0 0 28 28" aria-hidden="true"><circle cx="14" cy="14" r="14" fill="currentColor" /><text x="14" y="19.5" text-anchor="middle">W</text></svg>
            </a>
            {/* open.spotify.com links hand off to the Spotify app on phones. */}
            {d.spotify && (
              <a class={`spotify ${roundButton} text-spotify`} target="_blank" rel="noopener" aria-label="Open on Spotify" title="Open on Spotify"
                href={`https://open.spotify.com/album/${encodeURIComponent(d.spotify)}`}>
                <svg width="28" height="28" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M12 0C5.4 0 0 5.4 0 12s5.4 12 12 12 12-5.4 12-12S18.66 0 12 0zm5.521 17.34c-.24.359-.66.48-1.021.24-2.82-1.74-6.36-2.101-10.561-1.141-.418.122-.779-.179-.899-.539-.12-.421.18-.78.54-.9 4.56-1.021 8.52-.6 11.64 1.32.42.18.479.659.301 1.02zm1.44-3.3c-.301.42-.841.6-1.262.3-3.239-1.98-8.159-2.58-11.939-1.38-.479.12-1.02-.12-1.14-.6-.12-.48.12-1.021.6-1.141C9.6 9.9 15 10.561 18.72 12.84c.361.181.54.78.241 1.2zm.12-3.36C15.24 8.4 8.82 8.16 5.16 9.301c-.6.179-1.2-.181-1.38-.721-.18-.601.18-1.2.72-1.381 4.26-1.26 11.28-1.02 15.721 1.621.539.3.719 1.02.419 1.56-.299.421-1.02.599-1.559.3z" /></svg>
              </a>
            )}
          </div>
        </div>

        {api.value !== 'failed' && (
          // Until the ratings arrive the row keeps its place, so nothing jumps when they do.
          <div class={`grid gap-0.5 ${api.value === 'loading' ? 'invisible' : ''}`}>
            <div class="flex min-h-10 items-center justify-between gap-3">
              {edit ? (
                // Pull the stars left so the first star lines up with the title, not its 40px tap box.
                <div class={`stars-edit -ml-2.5 flex gap-0.5 ${settled ? 'settled' : ''}`} role="radiogroup" aria-label="Your rating"
                  onMouseOver={e => {
                    const at = +((e.target as Element).closest('button')?.dataset.star || 0);
                    if (at !== hover) setSettled(false);
                    setHover(at);
                  }}
                  onMouseLeave={() => { setSettled(false); setHover(0); }}>
                  {[1, 2, 3, 4, 5].map(i => (
                    <button type="button" role="radio" key={i} data-star={i} title={String(i)} aria-label={`${i} star${i > 1 ? 's' : ''}`}
                      aria-checked={i === r.rating} tabIndex={i === (r.rating || 1) ? 0 : -1}
                      class={`${iconButton} hover:bg-control active:scale-90 ${i <= r.rating ? 'on' : ''} ${i <= hover ? 'hover' : ''}`}
                      ref={b => { starRefs.current[i - 1] = b; }}
                      onClick={() => { setSettled(true); rate(i); }} onKeyDown={e => onStarKey(e, i)}>
                      <Star size={26} />
                    </button>
                  ))}
                </div>
              ) : r.rating ? (
                <span class="stars-view -ml-[3px] flex" role="img" aria-label={`Rated ${r.rating} of 5`}>
                  {[1, 2, 3, 4, 5].map(i => <Star key={i} size={24} class={`mx-px block ${i <= r.rating ? 'text-gold' : 'text-off'}`} />)}
                </span>
              ) : (
                <p class="m-0 text-muted">Not rated yet</p>
              )}
              {edit ? (
                <button type="button" class={`${iconButton} ${r.favourite ? 'text-fav' : 'text-off'} enabled:hover:bg-control enabled:active:scale-90 disabled:cursor-default disabled:opacity-60`}
                  aria-pressed={r.favourite} aria-label="Favourite" disabled={!r.rating} title={r.rating ? 'Favourite' : 'Rate it first to favourite it'}
                  onClick={() => r.rating && change(li, { ...r, favourite: !r.favourite })}>
                  <Heart />
                </button>
              ) : r.favourite && (
                <span class={`${iconButton} text-fav`} role="img" aria-label="A favourite" title="A favourite"><Heart /></span>
              )}
            </div>
            {when && !Number.isNaN(when.getTime()) && <p class="m-0 text-[12.5px] text-muted">Rated {longDate.format(when)}</p>}
          </div>
        )}

        {/* Always in the page, so screen readers hear "Saved" and errors as they appear. */}
        <p class={`-mt-1 mb-0 text-[12.5px] transition-opacity duration-300 empty:hidden ${n?.kind === 'err' ? 'font-medium text-error' : 'text-muted'} ${n && 'fading' in n && n.fading ? 'opacity-0' : ''}`} aria-live="polite">{n?.text}</p>

        {edit && !!r.rating && (
          <div class="flex min-h-5 items-center text-[13px]">
            {asking ? (
              // Clearing a rating asks first, in place.
              <span class="flex items-baseline gap-2.5 whitespace-nowrap text-text">
                <span>Clear rating?</span>
                <button type="button" class={`${linkish} text-text hover:text-error`}
                  onClick={() => { endConfirm(false); change(li, null); dialog.focus(); }}>Yes</button>
                <button type="button" class={linkish} ref={cancelRef} onClick={() => endConfirm(true)}>Cancel</button>
              </span>
            ) : (
              <button type="button" class={linkish} ref={clearRef}
                onClick={startConfirm}>Clear rating</button>
            )}
          </div>
        )}

        {pills.length > 0 && (
          <ul class="m-0 flex list-none flex-wrap gap-1.5 p-0" aria-label="On these lists">
            {pills.map(p => <li key={p.text} class={`pill ${p.kind}`}>{p.kind === 'winner' && <Star size={12} />}{p.text}</li>)}
          </ul>
        )}
      </div>
    </div>
  );
}
