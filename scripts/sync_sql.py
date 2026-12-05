"""Write SQL that syncs the 1001 snapshots in data/ into D1.

    python3 scripts/sync_sql.py            # writes seed/albums.sql and seed/ratings.sql
    npx wrangler d1 execute albums --remote --file seed/albums.sql
    npx wrangler d1 execute albums --remote --file seed/ratings.sql

The weekly workflow (.github/workflows/sync-1001.yml) does exactly this. Both files are safe to re-run.

albums.sql upserts albums by Spotify id, refreshes their 1001 stats, and takes albums that have left
the 1001 pool off the 1001albums list (the album and any rating stay).
ratings.sql adds a 1001 rating only for an album with no rating in D1, so a rating made on the site
always wins and is never overwritten.
"""
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATS = ROOT / "data" / "albums-stats.json"
PROJECT = ROOT / "data" / "project-cqkh42.json"
OUT = ROOT / "seed"
LIST = "1001albums"


def q(v):
    """Quote a value as an SQL literal."""
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, float)):
        return repr(v)
    if not isinstance(v, str):
        v = json.dumps(v, separators=(",", ":"), ensure_ascii=False)
    return "'" + v.replace("'", "''") + "'"


def year(album):
    y = (album.get("releaseDate") or "")[:4]
    return int(y) if y.isdigit() else None


def covers(album):
    return sorted(
        ({"url": i["url"], "width": i["width"], "height": i["height"]} for i in album.get("images") or []),
        key=lambda i: -i["width"],
    )


def albums_sql(albums):
    out = []
    if len(albums) < 1000:
        # The pool has ~1100 albums; a short response is a bad fetch, not 100 albums leaving.
        raise SystemExit(f"Only {len(albums)} albums in the snapshot; refusing to sync")
    for a in albums:
        out.append(
            "INSERT INTO albums (spotify_id, title, artist, year, genres, styles, covers) VALUES ("
            + ", ".join(q(v) for v in (a["spotifyId"], a["name"], a["artist"], year(a),
                                         a.get("genres") or [], a.get("styles") or [], covers(a)))
            + ") ON CONFLICT (spotify_id) DO UPDATE SET title = excluded.title, artist = excluded.artist,"
            " year = excluded.year, genres = excluded.genres, styles = excluded.styles, covers = excluded.covers;"
        )
        # WHERE true: SQLite needs it to tell an upsert's ON CONFLICT from a join's ON.
        out.append(
            "INSERT INTO album_lists (album_id, list_id, external_id, url, votes, average_rating, controversial_score) "
            f"SELECT a.id, l.id, {q(a['id'])}, {q(a.get('globalReviewsUrl'))}, {q(a.get('votes'))}, "
            f"{q(a.get('averageRating'))}, {q(a.get('controversialScore'))} "
            f"FROM albums a, lists l WHERE a.spotify_id = {q(a['spotifyId'])} AND l.slug = {q(LIST)} "
            "ON CONFLICT (album_id, list_id) DO UPDATE SET external_id = excluded.external_id, url = excluded.url,"
            " votes = excluded.votes, average_rating = excluded.average_rating,"
            " controversial_score = excluded.controversial_score;"
        )
    keep = ", ".join(q(a["spotifyId"]) for a in albums)
    out.append(
        "DELETE FROM album_lists WHERE list_id = (SELECT id FROM lists WHERE slug = " + q(LIST) + ") "
        f"AND album_id IN (SELECT id FROM albums WHERE spotify_id IS NULL OR spotify_id NOT IN ({keep}));"
    )
    return out


def ratings_sql(history):
    out = []
    for h in history:
        r = h.get("rating")
        if not isinstance(r, int):  # unrated, or "did-not-listen"
            continue
        # 1001 records when an album was generated, not when it was rated; it's the closest date it has.
        rated_at = h["generatedAt"]
        out.append(
            "INSERT INTO ratings (album_id, rating, favourite, rated_at) "
            f"SELECT id, {r}, 0, {q(rated_at)} FROM albums WHERE spotify_id = {q(h['album']['spotifyId'])} "
            "ON CONFLICT (album_id) DO NOTHING;"
        )
    return out


def main():
    albums = json.loads(STATS.read_text())["albums"]
    history = json.loads(PROJECT.read_text())["history"]
    OUT.mkdir(exist_ok=True)
    a, r = albums_sql(albums), ratings_sql(history)
    (OUT / "albums.sql").write_text("\n".join(a) + "\n")
    (OUT / "ratings.sql").write_text("\n".join(r) + "\n")
    print(f"Wrote {OUT / 'albums.sql'} ({len(albums)} albums) and {OUT / 'ratings.sql'} ({len(r)} ratings)")


if __name__ == "__main__":
    main()
