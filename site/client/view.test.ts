import { describe, expect, it } from 'vitest';
import { type Album, type Row, tidyRating, toAlbums } from './albums';
import { albumHash, albumIdIn, arrange, divide, readView, type Sort, select, writeView } from './view';

const row = (title: string, artist: string, more: Partial<Row> = {}): Row => ({ id: 1, title, artist, ...more });
const titles = (albums: Album[]) => albums.map(a => a.title);
const sorted = (rows: Row[], sort: Sort, ascending = true) => titles(arrange(toAlbums(rows), { sort, ascending }));

describe('sorting', () => {
  it('ignores case, accents, leading punctuation and a leading "The" on artists', () => {
    const rows = [row('d', 'The Doors'), row('c', 'cream'), row('b', 'Björk'), row('b2', 'Bjork Two'), row('a', '...Abba')];
    expect(sorted(rows, 'artist')).toEqual(['a', 'b', 'b2', 'c', 'd']);
    expect(sorted([row('The Wall', 'x'), row('...And Justice', 'x'), row('Blue', 'x')], 'name')).toEqual(['...And Justice', 'Blue', 'The Wall']);
  });

  it('settles ties by artist, then year, the same way round when flipped', () => {
    const rows = [row('b', 'B', { year: 1970 }), row('a', 'A', { year: 1970 }), row('old', 'Z', { year: 1960 })];
    expect(sorted(rows, 'year')).toEqual(['old', 'a', 'b']);
    expect(sorted(rows, 'year', false)).toEqual(['a', 'b', 'old']);
    const same = [row('second', 'A', { year: 1980 }), row('first', 'A', { year: 1970 }), row('b', 'B')];
    expect(sorted(same, 'artist', false)).toEqual(['b', 'first', 'second']);
  });

  it('puts albums with no length last both ways', () => {
    const rows = [row('none', 'A'), row('long', 'A', { durationMs: 9 }), row('short', 'A', { durationMs: 1 })];
    expect(sorted(rows, 'length')).toEqual(['short', 'long', 'none']);
    expect(sorted(rows, 'length', false)).toEqual(['long', 'short', 'none']);
  });

  it('settles ties in length by artist, flipped along with it', () => {
    const rows = [row('b', 'B', { durationMs: 5 }), row('a', 'A', { durationMs: 5 })];
    expect(sorted(rows, 'length')).toEqual(['a', 'b']);
    expect(sorted(rows, 'length', false)).toEqual(['b', 'a']);
  });

  it('puts unrated albums last both ways, their favourites first', () => {
    const rows = [
      row('none', 'A'), row('fav', 'B', { favourite: true }), row('one', 'A', { rating: 1 }),
      row('five', 'A', { rating: 5 }), row('five fav', 'B', { rating: 5, favourite: true }),
    ];
    expect(sorted(rows, 'rating')).toEqual(['five fav', 'five', 'one', 'fav', 'none']);
    expect(sorted(rows, 'rating', false)).toEqual(['one', 'five', 'five fav', 'fav', 'none']);
  });

  it('shuffles without losing albums or touching the list it was given', () => {
    const albums = toAlbums(Array.from({ length: 50 }, (_, i) => row(`t${i}`, 'A')));
    const before = titles(albums);
    expect(titles(arrange(albums, { sort: 'random', ascending: true })).sort()).toEqual([...before].sort());
    expect(titles(albums)).toEqual(before);
  });
});

describe('filter, search and divider', () => {
  const albums = toAlbums([
    row('Homogenic', 'Björk', { rating: 5 }), row('Back in Black', 'AC/DC', { favourite: true }), row('Blue', 'Joni Mitchell'),
  ]);

  it('filters by rating and favourite', () => {
    const show = (filter: 'all' | 'rated' | 'unrated' | 'favourite') => titles(select(albums, { filter, search: '' }));
    expect(show('all')).toHaveLength(3);
    expect(show('rated')).toEqual(['Homogenic']);
    expect(show('unrated')).toEqual(['Back in Black', 'Blue']);
    expect(show('favourite')).toEqual(['Back in Black']);
  });

  it('finds every word, in the title or artist, whatever the accents and punctuation', () => {
    const find = (search: string) => titles(select(albums, { filter: 'all', search }));
    expect(find('BJORK homo')).toEqual(['Homogenic']);
    expect(find('acdc')).toEqual(['Back in Black']);
    expect(find('blue bjork')).toEqual([]);
    expect(find('  ')).toHaveLength(3);
  });

  it('divides rated from unrated only when sorted by rating with some of each', () => {
    expect(divide(albums, 'rating')).toEqual({ before: albums[1], text: 'Not rated yet · 2' });
    expect(divide(albums, 'artist')).toBeNull();
    expect(divide(albums.slice(1), 'rating')).toBeNull();
    expect(divide(albums.slice(0, 1), 'rating')).toBeNull();
  });
});

describe('the URL', () => {
  it('round-trips a view and leaves out the defaults', () => {
    const url = '?sort=year&order=desc&show=favourite&q=joni+m';
    expect(readView(url)).toEqual({ sort: 'year', ascending: false, filter: 'favourite', search: 'joni m' });
    expect(writeView(readView(url))).toBe(url);
    expect(writeView(readView(''))).toBe('');
  });

  it('ignores values it does not know', () => {
    expect(readView('?sort=bogus&show=bogus')).toEqual({ sort: 'random', ascending: true, filter: 'all', search: '' });
  });
});

describe('album links', () => {
  it('reads back the id, whatever the title', () => {
    expect(albumHash({ id: 12, title: "Sgt. Pepper's" })).toBe('#album/12-sgt-peppers');
    for (const title of ['Rumours', '1999', '( )', 'Ágætis byrjun', '風街ろまん']) expect(albumIdIn(albumHash({ id: 7, title }))).toBe(7);
    expect(albumIdIn('#album/12')).toBe(12);
  });

  it('ignores anything else', () => {
    for (const hash of ['', '#album/', '#album/rumours', '#album/12x', '#grid', '#album/%E0%A4%A']) expect(albumIdIn(hash)).toBeNull();
  });
});

describe('albums from the API', () => {
  it('drops links and covers on hosts it does not expect, and sorts covers by size', () => {
    const [a] = toAlbums([row('x', 'y', {
      url: 'https://evil.example/', wikipediaUrl: 'http://en.wikipedia.org/wiki/X',
      covers: [{ url: 'https://i.scdn.co/b', width: 640 }, { url: 'https://evil.example/c', width: 300 }, { url: 'https://i.scdn.co/a', width: 64 }],
    })]);
    expect(a).toMatchObject({ url: null, wikipediaUrl: null });
    expect(a.covers.map(c => c.width)).toEqual([64, 640]);
  });

  it('keeps only sensible ratings', () => {
    expect(tidyRating({ rating: 9, favourite: true, ratedAt: 'x' })).toEqual({ rating: 0, favourite: true, ratedAt: null });
    expect(tidyRating({ rating: 3, ratedAt: 'x' })).toEqual({ rating: 3, favourite: false, ratedAt: 'x' });
  });
});
