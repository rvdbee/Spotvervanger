"""SQLite-opslag voor spots, verzonden downloads en instellingen.

Ontworpen voor miljoenen spots:
- `spots.id` is chronologisch (tijdstempel << 20 | hash), zodat "nieuwste eerst"
  gewoon de primaire sleutel achteruit leest en de zoekindex vroeg kan stoppen.
- Een FTS5-zoekindex (met prefix-index) voor zoeken op woorden en woorddelen.
- Tellers per categorie en een series-overzicht worden door triggers bijgehouden,
  zodat die schermen niet alle spots hoeven door te lopen.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import zlib
from pathlib import Path

from .releases import parse_release, normalize_key
from .spotnet import SpotHeader, CATEGORIES

SCHEMA_VERSION = 2
ID_BITS = 20
ID_MASK = (1 << ID_BITS) - 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS spots (
    id          INTEGER PRIMARY KEY,      -- stamp << 20 | crc32(messageid) & 0xFFFFF
    messageid   TEXT NOT NULL UNIQUE,
    artnum      INTEGER DEFAULT 0,
    title       TEXT NOT NULL,
    tag         TEXT DEFAULT '',
    poster      TEXT DEFAULT '',
    hcat        INTEGER DEFAULT 0,
    category    TEXT DEFAULT 'films',
    subcats     TEXT DEFAULT '{}',
    genre       TEXT DEFAULT '',
    size        INTEGER DEFAULT 0,
    stamp       INTEGER DEFAULT 0,
    name        TEXT DEFAULT '',
    namekey     TEXT DEFAULT '',
    year        INTEGER,
    kind        TEXT DEFAULT 'film',
    season      INTEGER,
    season_end  INTEGER,
    episode     INTEGER,
    episode_end INTEGER,
    is_pack     INTEGER DEFAULT 0,
    resolution  INTEGER DEFAULT 0,
    nlsub       INTEGER DEFAULT 0,
    rel         TEXT DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS ix_spots_cat ON spots(category);
CREATE INDEX IF NOT EXISTS ix_spots_show ON spots(namekey) WHERE kind = 'serie';

CREATE TABLE IF NOT EXISTS cat_counts (category TEXT PRIMARY KEY, n INTEGER NOT NULL DEFAULT 0);

CREATE TABLE IF NOT EXISTS shows (
    namekey TEXT PRIMARY KEY, name TEXT, latest INTEGER, n INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_shows_latest ON shows(latest);
CREATE TABLE IF NOT EXISTS show_seasons (
    namekey TEXT, season INTEGER, season_end INTEGER, is_pack INTEGER,
    eps INTEGER DEFAULT 0, n INTEGER DEFAULT 0, latest INTEGER,
    PRIMARY KEY (namekey, season, season_end, is_pack)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS show_eps (
    namekey TEXT, season INTEGER, episode INTEGER,
    PRIMARY KEY (namekey, season, episode)) WITHOUT ROWID;

CREATE TRIGGER IF NOT EXISTS spots_count_ai AFTER INSERT ON spots BEGIN
  INSERT INTO cat_counts(category, n) VALUES (new.category, 1)
    ON CONFLICT(category) DO UPDATE SET n = n + 1;
END;
CREATE TRIGGER IF NOT EXISTS spots_count_ad AFTER DELETE ON spots BEGIN
  UPDATE cat_counts SET n = n - 1 WHERE category = old.category;
END;
CREATE TRIGGER IF NOT EXISTS spots_show_ai AFTER INSERT ON spots
WHEN new.kind = 'serie' AND new.namekey != '' AND (new.season IS NOT NULL OR new.is_pack = 1) BEGIN
  INSERT INTO shows(namekey, name, latest, n) VALUES (new.namekey, new.name, new.stamp, 1)
    ON CONFLICT(namekey) DO UPDATE SET n = n + 1,
      name = CASE WHEN excluded.latest >= latest THEN excluded.name ELSE name END,
      latest = MAX(latest, excluded.latest);
  INSERT INTO show_seasons(namekey, season, season_end, is_pack, n, latest)
    VALUES (new.namekey, IFNULL(new.season, -1), IFNULL(new.season_end, -1), new.is_pack, 1, new.stamp)
    ON CONFLICT(namekey, season, season_end, is_pack) DO UPDATE SET n = n + 1, latest = MAX(latest, excluded.latest);
  INSERT OR IGNORE INTO show_eps(namekey, season, episode)
    SELECT new.namekey, new.season, new.episode WHERE new.episode IS NOT NULL AND new.is_pack = 0;
END;
CREATE TRIGGER IF NOT EXISTS show_eps_ai AFTER INSERT ON show_eps BEGIN
  UPDATE show_seasons SET eps = eps + 1
   WHERE namekey = new.namekey AND season = new.season AND season_end = -1 AND is_pack = 0;
END;

CREATE TABLE IF NOT EXISTS downloads (
    messageid   TEXT PRIMARY KEY,
    title       TEXT,
    sent_at     INTEGER,
    nzo_id      TEXT DEFAULT '',
    namekey     TEXT DEFAULT '',
    season      INTEGER,
    episode     INTEGER
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS sync_state (grp TEXT PRIMARY KEY, last INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS runtime (key TEXT PRIMARY KEY, value TEXT);
"""

FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS spots_fts USING fts5(
    title, poster, tag, content='spots', content_rowid='id',
    tokenize='unicode61 remove_diacritics 2', prefix='2 3 4', detail='none');
CREATE TRIGGER IF NOT EXISTS spots_fts_ai AFTER INSERT ON spots BEGIN
  INSERT INTO spots_fts(rowid, title, poster, tag) VALUES (new.id, new.title, new.poster, new.tag);
END;
CREATE TRIGGER IF NOT EXISTS spots_fts_ad AFTER DELETE ON spots BEGIN
  INSERT INTO spots_fts(spots_fts, rowid, title, poster, tag) VALUES ('delete', old.id, old.title, old.poster, old.tag);
END;
"""

INSERT_SQL = (
    "INSERT OR IGNORE INTO spots(id, messageid, artnum, title, tag, poster, hcat, category, subcats, genre, "
    "size, stamp, name, namekey, year, kind, season, season_end, episode, episode_end, is_pack, "
    "resolution, nlsub, rel) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)")

DEFAULT_SETTINGS = {
    "nntp_host": "news.eweka.nl",
    "nntp_port": 563,
    "nntp_ssl": True,
    "nntp_user": "",
    "nntp_pass": "",
    "sab_url": "http://localhost:8080",
    "sab_apikey": "",
    "sab_cat_films": "movies",
    "sab_cat_series": "tv",
    "sab_cat_other": "",
    "history_days": 0,          # zoveel dagen geschiedenis ophalen, 0 = alles wat de server heeft
    "sync_interval_min": 30,    # 0 = alleen handmatig
    "pref_resolution": 2160,
    "pref_max_resolution": 2160,
    "pref_nlsub": True,
    "pref_require_nlsub": False,
    "pref_hdr": True,
    "pref_avoid_3d": True,
    "hide_erotiek": True,
    "blocked_posters": "",
}

SECRET_KEYS = {"nntp_pass", "sab_apikey"}


def spot_id(stamp: int, messageid: str) -> int:
    return (max(int(stamp or 0), 0) << ID_BITS) | (zlib.crc32(messageid.encode("utf-8", "replace")) & ID_MASK)


def _compact_rel(d: dict) -> dict:
    """Alleen ingevulde kwaliteitsvelden bewaren (scheelt veel ruimte bij miljoenen spots)."""
    skip = {"name", "key", "year", "kind", "season", "season_end", "episode", "episode_end", "is_pack"}
    return {k: v for k, v in d.items() if v and k not in skip}


def _fts_terms(word: str) -> list[str]:
    return [t for t in re.split(r"[\W_]+", word) if t]


class DB:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self.local = threading.local()
        self.fts = False
        c = self.conn()
        self._migrate(c)

    def conn(self) -> sqlite3.Connection:
        c = getattr(self.local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA cache_size=-65536")       # 64 MB cache
            c.execute("PRAGMA mmap_size=536870912")     # 512 MB memory-mapped lezen
            c.execute("PRAGMA temp_store=MEMORY")
            self.local.c = c
        return c

    # --- schema / migratie ---
    def _migrate(self, c: sqlite3.Connection):
        version = c.execute("PRAGMA user_version").fetchone()[0]
        has_spots = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='spots'").fetchone()
        old_rows: list = []
        c.execute("BEGIN IMMEDIATE")
        try:
            if has_spots and version < SCHEMA_VERSION:
                # Versie 1: spots bewaren, tabel opnieuw opbouwen in het nieuwe formaat
                old_rows = c.execute(
                    "SELECT messageid, artnum, title, tag, poster, hcat, subcats, size, stamp FROM spots").fetchall()
                for stmt in ("DROP TRIGGER IF EXISTS spots_ai", "DROP TRIGGER IF EXISTS spots_ad",
                             "DROP TABLE IF EXISTS spots_fts", "DROP TABLE spots"):
                    c.execute(stmt)
            for stmt in _split_sql(SCHEMA):
                c.execute(stmt)
            try:
                for stmt in _split_sql(FTS_SCHEMA):
                    c.execute(stmt)
                self.fts = True
            except sqlite3.OperationalError:
                self.fts = False  # SQLite zonder FTS5: terugvallen op LIKE
            if old_rows:
                from .spotnet import genre_of
                headers = []
                for r in old_rows:
                    try:
                        subcats = json.loads(r["subcats"] or "{}")
                    except ValueError:
                        subcats = {}
                    headers.append(SpotHeader(messageid=r["messageid"], title=r["title"], tag=r["tag"] or "",
                                              poster=r["poster"] or "", hcat=r["hcat"] or 0, subcats=subcats,
                                              size=r["size"] or 0, stamp=r["stamp"] or 0, artnum=r["artnum"] or 0))
                self._insert(c, headers, genre_of)
            c.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            c.commit()
        except Exception:
            c.rollback()
            raise

    def rebuild_summaries(self):
        """Tellers en series-overzicht opnieuw berekenen (na het opschonen van oude spots)."""
        c = self.conn()
        with c:
            c.execute("DELETE FROM cat_counts")
            c.execute("INSERT INTO cat_counts(category, n) SELECT category, COUNT(*) FROM spots GROUP BY category")
            c.execute("DELETE FROM shows")
            c.execute("DELETE FROM show_seasons")
            c.execute("DELETE FROM show_eps")
            cond = "kind = 'serie' AND namekey != '' AND (season IS NOT NULL OR is_pack = 1)"
            c.execute(f"""INSERT INTO shows(namekey, name, latest, n)
                SELECT namekey, (SELECT x.name FROM spots x WHERE x.namekey = s.namekey AND x.kind = 'serie'
                                 ORDER BY x.id DESC LIMIT 1), MAX(stamp), COUNT(*)
                FROM spots s WHERE {cond} GROUP BY namekey""")
            c.execute(f"""INSERT INTO show_eps(namekey, season, episode)
                SELECT DISTINCT namekey, season, episode FROM spots
                WHERE {cond} AND is_pack = 0 AND season IS NOT NULL AND episode IS NOT NULL""")
            c.execute(f"""INSERT INTO show_seasons(namekey, season, season_end, is_pack, n, latest, eps)
                SELECT namekey, IFNULL(season, -1), IFNULL(season_end, -1), is_pack, COUNT(*), MAX(stamp),
                       CASE WHEN is_pack = 0 THEN COUNT(DISTINCT episode) ELSE 0 END
                FROM spots WHERE {cond} GROUP BY 1, 2, 3, 4""")

    # --- instellingen ---
    def settings(self) -> dict:
        out = dict(DEFAULT_SETTINGS)
        for row in self.conn().execute("SELECT key, value FROM settings"):
            try:
                out[row["key"]] = json.loads(row["value"])
            except Exception:
                out[row["key"]] = row["value"]
        return out

    def save_settings(self, values: dict):
        c = self.conn()
        with c:
            for k, v in values.items():
                if k not in DEFAULT_SETTINGS:
                    continue
                default = DEFAULT_SETTINGS[k]
                if isinstance(default, bool):
                    v = bool(v) if not isinstance(v, str) else v.lower() in ("1", "true", "on", "ja")
                elif isinstance(default, int) and not isinstance(default, bool):
                    v = int(v or 0)
                c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)", (k, json.dumps(v)))

    # --- sync-state ---
    def get_last(self, grp: str) -> int:
        row = self.conn().execute("SELECT last FROM sync_state WHERE grp=?", (grp,)).fetchone()
        return row["last"] if row else 0

    def set_last(self, grp: str, last: int):
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO sync_state(grp, last) VALUES (?, ?)", (grp, last))

    # --- gedeelde status tussen processen ---
    def runtime_get(self, key: str):
        row = self.conn().execute("SELECT value FROM runtime WHERE key=?", (key,)).fetchone()
        try:
            return json.loads(row[0]) if row else None
        except ValueError:
            return None

    def runtime_set(self, key: str, value):
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO runtime(key, value) VALUES (?, ?)", (key, json.dumps(value)))

    # --- spots ---
    @staticmethod
    def _row(s: SpotHeader, genre_fn) -> tuple:
        r = parse_release(s.title)
        cat = s.category
        if cat == "films" and r.kind == "serie":
            cat = "series"
        kind = "serie" if cat == "series" else ("film" if cat == "films" else "overig")
        stamp = s.stamp or int(time.time())
        return (
            spot_id(stamp, s.messageid), s.messageid, s.artnum, s.title, s.tag, s.poster, s.hcat, cat,
            json.dumps(s.subcats, separators=(",", ":")), genre_fn(s.hcat, s.subcats), s.size, stamp,
            r.name, r.key, r.year, kind, r.season, r.season_end, r.episode, r.episode_end,
            int(r.is_pack), r.resolution, int(r.nlsub or r.dutch),
            json.dumps(_compact_rel(r.to_dict()), separators=(",", ":")),
        )

    def _insert(self, c: sqlite3.Connection, spots: list[SpotHeader], genre_fn) -> int:
        rows = [self._row(s, genre_fn) for s in spots]
        if not rows:
            return 0
        added = max(c.executemany(INSERT_SQL, rows).rowcount, 0)
        if added < len(rows):
            # Overgeslagen: al aanwezig (normaal) of, heel zelden, een botsende id -> opnieuw met id+1
            mids = [r[1] for r in rows]
            present = set()
            for i in range(0, len(mids), 500):
                part = mids[i:i + 500]
                present |= {x[0] for x in c.execute(
                    f"SELECT messageid FROM spots WHERE messageid IN ({','.join('?' * len(part))})", part)}
            for r in rows:
                if r[1] in present:
                    continue
                for bump in range(1, 50):
                    if c.execute(INSERT_SQL, (r[0] + bump,) + r[1:]).rowcount:
                        added += 1
                        break
        return added

    def add_spots(self, spots: list[SpotHeader], genre_fn) -> int:
        c = self.conn()
        with c:
            return self._insert(c, spots, genre_fn)

    def oldest(self) -> tuple[int, int]:
        """(laagste artikelnummer, oudste tijdstempel) in de database."""
        row = self.conn().execute("SELECT MIN(artnum), MIN(stamp) FROM spots WHERE artnum > 0").fetchone()
        return (row[0] or 0, row[1] or 0)

    def count(self) -> int:
        return sum(self.category_counts().values())

    def category_counts(self) -> dict:
        out = {c: 0 for c in CATEGORIES}
        for row in self.conn().execute("SELECT category, n FROM cat_counts"):
            out[row["category"]] = row["n"]
        return out

    def fts_match(self, q: str, prefix: bool = True) -> str | None:
        """Zet een zoekopdracht om naar een FTS5-expressie: alle woorden moeten voorkomen
        (met prefix=True ook als begin van een langer woord), woorden met een - ervoor niet."""
        if not self.fts:
            return None
        pos, neg = [], []
        for w in q.split():
            if w.startswith("-") and len(w) > 1:
                neg += _fts_terms(w[1:])
            else:
                pos += _fts_terms(w)
        if not pos:
            return None
        quote = lambda t: '"' + t.replace('"', '""') + '"'
        expr = " AND ".join(quote(t) + ("*" if prefix else "") for t in pos)
        if neg:
            expr = f"({expr}) NOT ({' OR '.join(quote(t) + '*' for t in neg)})"
        return expr

    @staticmethod
    def _like_sql(q: str) -> tuple[list[str], list]:
        sql, args = [], []
        for word in q.split():
            neg = word.startswith("-") and len(word) > 1
            w = word[1:] if neg else word
            if neg:
                sql.append("(s.title NOT LIKE ? AND s.poster NOT LIKE ? AND s.tag NOT LIKE ?)")
            else:
                sql.append("(s.title LIKE ? OR s.poster LIKE ? OR s.tag LIKE ?)")
            args += [f"%{w}%"] * 3
        return sql, args

    def get_spot(self, messageid: str) -> dict | None:
        row = self.conn().execute("SELECT * FROM spots WHERE messageid=?", (messageid,)).fetchone()
        return row_to_dict(row) if row else None

    def query_spots(self, category: str | None = None, q: str = "", since: int = 0,
                    min_res: int = 0, nlsub: bool = False, hide_downloaded: bool = False,
                    exclude_categories: list[str] | None = None, blocked_posters: list[str] | None = None,
                    limit: int = 1000) -> list[dict]:
        where: list[str] = []
        args: list = []
        if category:
            where.append("s.category = ?")
            args.append(category)
        if exclude_categories:
            where.append(f"s.category NOT IN ({','.join('?' * len(exclude_categories))})")
            args += exclude_categories
        if blocked_posters:
            where.append(f"lower(s.poster) NOT IN ({','.join('?' * len(blocked_posters))})")
            args += [p.lower() for p in blocked_posters]
        if since:
            where.append("s.id >= ?")
            args.append(int(since) << ID_BITS)
        if min_res:
            where.append("s.resolution >= ?")
            args.append(min_res)
        if nlsub:
            where.append("s.nlsub = 1")
        if hide_downloaded:
            where.append("d.messageid IS NULL")
        cols = "s.*, d.sent_at AS downloaded_at"
        exact = self.fts_match(q, prefix=False) if q.strip() else None
        if exact:
            # Zoekindex van nieuw naar oud doorlopen en stoppen zodra er genoeg zijn. Eerst op hele
            # woorden (dat kan de index het snelst); levert dat te weinig op, dan ook woorddelen.
            sql = (f"SELECT {cols} FROM spots_fts f CROSS JOIN spots s ON s.id = f.rowid "
                   f"LEFT JOIN downloads d ON d.messageid = s.messageid "
                   f"WHERE f.spots_fts MATCH ? {''.join(' AND ' + w for w in where)} "
                   f"ORDER BY f.rowid DESC LIMIT ?")
            try:
                rows = self.conn().execute(sql, [exact] + args + [limit]).fetchall()
                if len(rows) < limit:
                    rows = self.conn().execute(sql, [self.fts_match(q, prefix=True)] + args + [limit]).fetchall()
                return [row_to_dict(r) for r in rows]
            except sqlite3.OperationalError:
                pass  # ongeldige zoekexpressie: val terug op LIKE
        if q.strip():
            ls, la = self._like_sql(q)
            where += ls
            args += la
        sql = (f"SELECT {cols} FROM spots s LEFT JOIN downloads d ON d.messageid = s.messageid "
               f"{'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY s.id DESC LIMIT ?")
        return [row_to_dict(r) for r in self.conn().execute(sql, args + [limit])]

    def shows_list(self, q: str = "", since: int = 0, limit: int = 400) -> list[dict]:
        """Series-overzicht uit de bijgehouden samenvatting (snel, ook bij miljoenen spots)."""
        where, args = [], []
        if since:
            where.append("latest >= ?")
            args.append(since)
        for w in q.split():
            key = normalize_key(w) or w.lower()
            where.append("(namekey LIKE ? OR name LIKE ?)")
            args += [f"%{key}%", f"%{w}%"]
        c = self.conn()
        shows = [dict(r) for r in c.execute(
            f"SELECT namekey, name, latest, n FROM shows {'WHERE ' + ' AND '.join(where) if where else ''} "
            f"ORDER BY latest DESC LIMIT ?", args + [limit])]
        if not shows:
            return []
        keys = [s["namekey"] for s in shows]
        ph = ",".join("?" * len(keys))
        seasons: dict[str, list] = {}
        for r in c.execute(f"SELECT * FROM show_seasons WHERE namekey IN ({ph}) ORDER BY namekey, season", keys):
            seasons.setdefault(r["namekey"], []).append(dict(r))
        dl = {r[0]: r[1] for r in c.execute(
            f"SELECT namekey, COUNT(*) FROM downloads WHERE namekey IN ({ph}) GROUP BY namekey", keys)}
        for s in shows:
            s["seasons"] = seasons.get(s["namekey"], [])
            s["downloaded"] = dl.get(s["namekey"], 0)
        return shows

    def spots_for_show(self, namekey: str) -> list[dict]:
        rows = self.conn().execute(
            "SELECT s.*, d.sent_at AS downloaded_at FROM spots s LEFT JOIN downloads d ON d.messageid = s.messageid "
            "WHERE s.namekey = ? AND s.kind = 'serie' ORDER BY s.id DESC", (namekey,))
        return [row_to_dict(r) for r in rows]

    def prune(self, older_than_days: int) -> int:
        cutoff = int(time.time()) - older_than_days * 86400
        with self.conn() as c:
            n = c.execute("DELETE FROM spots WHERE id < ? AND messageid NOT IN (SELECT messageid FROM downloads)",
                          (cutoff << ID_BITS,)).rowcount
        if n:
            self.rebuild_summaries()
        return n

    # --- downloads ---
    def mark_downloaded(self, spot: dict, nzo_id: str = ""):
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO downloads(messageid, title, sent_at, nzo_id, namekey, season, episode) "
                      "VALUES (?,?,?,?,?,?,?)",
                      (spot["messageid"], spot["title"], int(time.time()), nzo_id,
                       spot.get("namekey", ""), spot.get("season"), spot.get("episode")))

    def history(self, limit: int = 200) -> list[dict]:
        return [dict(r) for r in self.conn().execute(
            "SELECT * FROM downloads ORDER BY sent_at DESC LIMIT ?", (limit,))]

    def downloaded_ids(self) -> set[str]:
        return {r[0] for r in self.conn().execute("SELECT messageid FROM downloads")}

    def downloaded_episodes(self, namekey: str) -> set[tuple[int, int]]:
        return {(r["season"], r["episode"]) for r in self.conn().execute(
            "SELECT season, episode FROM downloads WHERE namekey=? AND season IS NOT NULL", (namekey,))}


def _split_sql(script: str) -> list[str]:
    """Splitst een SQL-script in losse statements (triggers bevatten zelf ';')."""
    out, buf, in_trigger = [], [], False
    for line in script.strip().splitlines():
        if not line.strip() or line.strip().startswith("--"):
            continue
        buf.append(line)
        up = line.strip().upper()
        if up.startswith("CREATE TRIGGER"):
            in_trigger = True
        if (in_trigger and up == "END;") or (not in_trigger and up.endswith(";")):
            out.append("\n".join(buf))
            buf, in_trigger = [], False
    if buf:
        out.append("\n".join(buf))
    return out


def row_to_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    for k in ("subcats", "rel"):
        if isinstance(d.get(k), str):
            try:
                d[k] = json.loads(d[k])
            except Exception:
                d[k] = {}
    return d
