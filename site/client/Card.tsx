// The album card: the cover, title, links, and the rating (stars you can set when signed in,
// read-only otherwise). It draws whatever album `current` holds; dialog.ts opens and closes the
// <dialog> it lives in, and handles the URL and stepping between albums.
import { useEffect, useLayoutEffect, useRef, useState } from 'preact/hooks';
import type { Album } from './albums';
import { canWrite, change, changed, clearMessages, current, failures, loginUrl, savedNote, signInTo } from './ratings';
import { longDate, minutes, modified } from './util';

const Star = ({ size, class: cls }: { size: number; class?: string }) => (
  <svg width={size} height={size} class={cls} aria-hidden="true"><use href="#i-star" /></svg>
);
const Heart = () => (
  <svg width="24" height="24" aria-hidden="true"><use href="#i-heart" /></svg>
);

const roundButton = 'grid size-10 flex-none place-items-center rounded-full transition-[background,transform] duration-[120ms] ease-out hover:bg-control active:scale-90';
const iconButton = 'grid size-10 place-items-center rounded-[10px] p-0 transition-[color,background,transform] duration-[120ms] ease-out';
const linkish = 'p-0 whitespace-nowrap text-muted underline hover:text-text';

// A home screen app has no reload button, so an expired sign-in offers the way back in right there.
const SignIn = () => loginUrl.value && (
  <>{' '}<a class="text-text underline" href={signInTo(location.pathname + location.search + location.hash)}>Sign in</a></>
);

/** "Radiohead", "Radiohead and Blur", "Radiohead, Blur and 3 more". */
const names = new Intl.ListFormat('en-GB');
const listed = (titles: string[]) => names.format(titles.length > 3 ? [...titles.slice(0, 2), `${titles.length - 2} more`] : titles);

/** What couldn't be saved, and why. In the card, a failure of its own album needs no name. */
function Failures() {
  const all = failures.value;
  if (!all.length) return null;
  const own = all.length === 1 && all[0].album === current.value;
  // One reason is enough; an expired sign-in is the one to act on.
  const { reason, signIn } = all.find(f => f.signIn) ?? all[all.length - 1];
  return (
    <p class="m-0 font-medium text-error">
      Couldn't save{own ? '' : ` your change${all.length > 1 ? 's' : ''} to ${listed(all.map(f => f.album.title))}`}. {reason}{signIn && <SignIn />}
    </p>
  );
}

/** Saves that failed with no card open, which would otherwise undo the change without a word. */
export function Toast({ onDismiss }: { onDismiss: () => void }) {
  if (current.value || !failures.value.length) return null;
  return (
    <div class="flex items-center gap-3 rounded-xl border border-line bg-card py-2 pr-2 pl-4 text-[13px] shadow-[0_10px_30px_-8px_rgba(0,0,0,.8)]">
      <Failures />
      <button type="button" class={`${linkish} flex-none px-2 py-1.5`} onClick={() => { clearMessages(); onDismiss(); }}>Dismiss</button>
    </div>
  );
}

type CoverOf = (a: Album) => string | null;

/** The cover: the tile's own image straight away, swapped for the largest size once it loads. */
function useCover(album: Album, coverOf: CoverOf) {
  const [src, setSrc] = useState<string | null>(null);
  useEffect(() => {
    const small = coverOf(album);
    setSrc(small);
    const big = album.covers.at(-1)?.url;
    if (!big || big === small) return;
    const pre = new Image();
    pre.onload = () => setSrc(big);
    pre.src = big;
    return () => { pre.onload = null; };
  }, [album, coverOf]);
  return [src, setSrc] as const;
}

export function Card({ dialog, coverOf }: { dialog: HTMLDialogElement; coverOf: CoverOf }) {
  const album = current.value;
  return album ? <Details album={album} dialog={dialog} coverOf={coverOf} key={album.id} /> : null;
}

function Details({ album, dialog, coverOf }: { album: Album; dialog: HTMLDialogElement; coverOf: CoverOf }) {
  changed.value; // redraw when any rating changes
  const { rating, favourite, ratedAt } = album;
  const edit = canWrite.value;
  const [cover, setCover] = useCover(album, coverOf);
  const [confirming, setConfirming] = useState(false);
  const [hover, setHover] = useState(0);
  const [settled, setSettled] = useState(false);
  const focusNext = useRef<'clear' | 'cancel' | null>(null);
  const clearRef = useRef<HTMLButtonElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const starRefs = useRef<(HTMLButtonElement | null)[]>([]);

  const asking = confirming && edit && !!rating;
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
    if (n && n !== rating) change(album, { rating: n, favourite, ratedAt: new Date().toISOString() });
  };
  const onStarKey = (e: KeyboardEvent, at: number) => {
    if (modified(e)) return;
    const moves: Record<string, number> = { ArrowRight: at + 1, ArrowUp: at + 1, ArrowLeft: at - 1, ArrowDown: at - 1, Home: 1, End: 5 };
    if (!(e.key in moves)) return;
    e.preventDefault();
    const n = Math.min(5, Math.max(1, moves[e.key]));
    rate(n);
    starRefs.current[n - 1]?.focus();
  };

  const when = rating && ratedAt ? new Date(ratedAt) : null;
  const meta = [album.artist, album.year, album.durationMs && minutes(album.durationMs)].filter(Boolean).join(' · ');

  return (
    <div class="d-root">
      {cover && <img class="d-cover" src={cover} alt="" onError={() => setCover(null)} />}
      <button type="button" class="d-close absolute top-2.5 right-2.5 grid size-8 place-items-center rounded-full bg-[rgba(14,14,15,.6)] text-white backdrop-blur-[8px] transition-colors hover:bg-[rgba(14,14,15,.85)]" aria-label="Close" onClick={() => dialog.close()}>
        <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" /></svg>
      </button>
      <div class="d-body grid gap-3.5 px-[18px] pt-4 pb-[18px]">
        <div class="flex items-center justify-between gap-3">
          <div class="min-w-0">
            <h2 class="m-0 text-[17px] leading-tight font-[650]" id="d-title">{album.title}</h2>
            <p class="mt-0.5 mb-0 text-muted">{meta}</p>
          </div>
          <div class="flex flex-none gap-1">
            {/* The 1001 data has the article for many albums; search Wikipedia for the rest. */}
            <a class={`wiki ${roundButton} text-[#f2f2f2]`} target="_blank" rel="noopener" aria-label="Wikipedia" title="Wikipedia"
              href={album.wikipediaUrl || `https://en.wikipedia.org/w/index.php?search=${encodeURIComponent(`${album.title} ${album.artist} album`)}`}>
              <svg width="28" height="28" viewBox="0 0 28 28" aria-hidden="true"><circle cx="14" cy="14" r="14" fill="currentColor" /><text x="14" y="19.5" text-anchor="middle">W</text></svg>
            </a>
            {/* open.spotify.com links hand off to the Spotify app on phones. */}
            {album.spotifyId && (
              <a class={`spotify ${roundButton} text-spotify`} target="_blank" rel="noopener" aria-label="Open on Spotify" title="Open on Spotify"
                href={`https://open.spotify.com/album/${encodeURIComponent(album.spotifyId)}`}>
                <svg width="28" height="28" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M12 0C5.4 0 0 5.4 0 12s5.4 12 12 12 12-5.4 12-12S18.66 0 12 0zm5.521 17.34c-.24.359-.66.48-1.021.24-2.82-1.74-6.36-2.101-10.561-1.141-.418.122-.779-.179-.899-.539-.12-.421.18-.78.54-.9 4.56-1.021 8.52-.6 11.64 1.32.42.18.479.659.301 1.02zm1.44-3.3c-.301.42-.841.6-1.262.3-3.239-1.98-8.159-2.58-11.939-1.38-.479.12-1.02-.12-1.14-.6-.12-.48.12-1.021.6-1.141C9.6 9.9 15 10.561 18.72 12.84c.361.181.54.78.241 1.2zm.12-3.36C15.24 8.4 8.82 8.16 5.16 9.301c-.6.179-1.2-.181-1.38-.721-.18-.601.18-1.2.72-1.381 4.26-1.26 11.28-1.02 15.721 1.621.539.3.719 1.02.419 1.56-.299.421-1.02.599-1.559.3z" /></svg>
              </a>
            )}
          </div>
        </div>

        <div class="grid gap-0.5">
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
                    aria-checked={i === rating} tabIndex={i === (rating || 1) ? 0 : -1}
                    class={`${iconButton} hover:bg-control active:scale-90 ${i <= rating ? 'on' : ''} ${i <= hover ? 'hover' : ''}`}
                    ref={b => { starRefs.current[i - 1] = b; }}
                    onClick={() => { setSettled(true); rate(i); }} onKeyDown={e => onStarKey(e, i)}>
                    <Star size={26} />
                  </button>
                ))}
              </div>
            ) : rating ? (
              <span class="stars-view -ml-[3px] flex" role="img" aria-label={`Rated ${rating} of 5`}>
                {[1, 2, 3, 4, 5].map(i => <Star key={i} size={24} class={`mx-px block ${i <= rating ? 'text-gold' : 'text-off'}`} />)}
              </span>
            ) : (
              <p class="m-0 text-muted">Not rated yet</p>
            )}
            {edit ? (
              <button type="button" class={`${iconButton} ${favourite ? 'text-fav' : 'text-off'} hover:bg-control active:scale-90`}
                aria-pressed={favourite} aria-label="Favourite" title="Favourite"
                onClick={() => change(album, { rating, favourite: !favourite, ratedAt })}>
                <Heart />
              </button>
            ) : favourite && (
              <span class={`${iconButton} text-fav`} role="img" aria-label="A favourite" title="A favourite"><Heart /></span>
            )}
          </div>
          {when && !Number.isNaN(when.getTime()) && <p class="m-0 text-[12.5px] text-muted">Rated {longDate.format(when)}</p>}
        </div>

        {/* Always in the page, so screen readers hear "Saved" and errors as they appear. */}
        <div class="-mt-1 text-[12.5px] empty:hidden" aria-live="polite">
          <Failures />
          {savedNote.value && <p class={`m-0 text-muted transition-opacity duration-300 ${savedNote.value === 'fading' ? 'opacity-0' : ''}`}>Saved</p>}
        </div>

        <div class="flex min-h-5 items-center justify-between gap-3 text-[13px]">
          <div>
            {edit && !!rating && (asking ? (
              // Clearing a rating asks first, in place.
              <span class="flex items-baseline gap-2.5 whitespace-nowrap text-text">
                <span>Clear rating?</span>
                <button type="button" class={`${linkish} text-text hover:text-error`}
                  onClick={() => { endConfirm(false); change(album, { rating: 0, favourite, ratedAt: null }); dialog.focus(); }}>Yes</button>
                <button type="button" class={linkish} ref={cancelRef} onClick={() => endConfirm(true)}>Cancel</button>
              </span>
            ) : (
              <button type="button" class={linkish} ref={clearRef}
                onClick={startConfirm}>Clear rating</button>
            ))}
          </div>
          {album.url && (
            <a class="ml-auto whitespace-nowrap text-muted no-underline hover:text-text" href={album.url} target="_blank" rel="noopener">Open on 1001 Albums ↗</a>
          )}
        </div>
      </div>
    </div>
  );
}
