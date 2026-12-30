"""Disposable in-process SQLite projection. Reads never create a workspace or a cache file."""
from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict
from threading import RLock

from image_manager import service as albums
from image_manager.library import display_name
from image_manager.yande_catalog import integer
from . import ledger as log

_LOCK = RLock()
_current = None


def _display_title(album):
    if "资料待核实" in album["tags"] and album["originalTitle"]:
        return "待核实 · " + album["originalTitle"]
    return display_name(album)


def _changes(previous, row):
    """Compare consecutive successful responses only. A gap is never proof of deletion."""
    if row["state"] in ("failed", "unavailable"):
        return previous, 0, 0, 0
    now = {str(i["post_id"]): i.get("md5") for i in row["items"]}
    if previous is None:
        return log.encode(now), 0, 0, 0
    before = json.loads(previous)
    changed = sum(1 for key, value in now.items() if value and before.get(key) and before[key] != value)
    return log.encode(now), len(now.keys()-before.keys()), len(before.keys()-now.keys()), changed


class Index:
    def __init__(self, folder):
        self.folder = folder
        self.files = ()
        self.hashes = []
        self.events = []
        self.tail = []
        self.album_revision = None
        self.manual = {k: [] for k in log.KINDS}
        self.latest = {}
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE fact(kind TEXT, number INTEGER, legacy TEXT DEFAULT '',
                decision TEXT DEFAULT 'undecided', note TEXT DEFAULT '', checked_at TEXT DEFAULT '',
                title TEXT DEFAULT '', state TEXT DEFAULT '', reason TEXT DEFAULT '', total INTEGER DEFAULT 0,
                verified INTEGER DEFAULT 0, missing INTEGER DEFAULT 0, variants INTEGER DEFAULT 0,
                items TEXT DEFAULT '[]', baseline TEXT, added INTEGER DEFAULT 0,
                removed INTEGER DEFAULT 0, changed INTEGER DEFAULT 0, PRIMARY KEY(kind, number));
            CREATE TABLE owned(kind TEXT, number INTEGER, name TEXT, registered INTEGER,
                PRIMARY KEY(kind, number));
            CREATE TABLE candidate(kind TEXT, number INTEGER, post_id INTEGER,
                PRIMARY KEY(kind, number, post_id));
            CREATE VIEW resources AS
            WITH keys AS (SELECT kind,number FROM fact UNION SELECT kind,number FROM owned)
            SELECT k.kind,k.number,coalesce(o.name,nullif(f.title,''),f.legacy,'') title,
                f.legacy!='' legacy,coalesce(o.registered,0) registered,coalesce(f.note,'') note,
                coalesce(f.decision,'undecided') decision,coalesce(f.reason,'') reason,
                coalesce(f.checked_at,'') checked_at,coalesce(f.total,0) total,
                coalesce(f.verified,0) verified,coalesce(f.missing,0) missing,coalesce(f.variants,0) variants,
                coalesce(f.added,0) added,coalesce(f.removed,0) removed,coalesce(f.changed,0) changed,
                coalesce(nullif(f.state,''),case when o.registered then 'registered' else 'unknown' end) state
            FROM keys k LEFT JOIN fact f USING(kind,number) LEFT JOIN owned o USING(kind,number);
        """)

    def project(self, event):
        action, kind, time = event["action"], event["kind"], event["time"]
        if (action not in log.ACTIONS or kind not in log.KINDS or not isinstance(time, str)
                or not isinstance(event["summary"], str)):
            raise ValueError("站点收集记录类型异常")
        if action == "import_legacy":
            for row in event["rows"]:
                n = integer(row["number"], "Pool")
                self.db.execute("""INSERT INTO fact(kind,number,legacy) VALUES (?,?,?)
                    ON CONFLICT DO UPDATE SET legacy=excluded.legacy""",
                    (kind, n, row["title"] or f"Pool #{n}"))
        else:
            a, b = integer(event["start"], "起始编号"), integer(event["end"], "结束编号")
            if not 0 <= b - a < (1_000_000 if action.endswith("_checked") else 100):
                raise ValueError("站点收集记录范围异常")
            if action == "decision":
                if event["decision"] not in log.DECISIONS or not isinstance(event["note"], str):
                    raise ValueError("站点收集决定异常")
                self.db.executemany("""INSERT INTO fact(kind,number,decision,note) VALUES (?,?,?,?)
                    ON CONFLICT DO UPDATE SET decision=excluded.decision, note=excluded.note""",
                    ((kind, n, event["decision"], event["note"]) for n in range(a, b + 1)))
            elif action == "scan":
                if [r["number"] for r in event["rows"]] != list(range(a, b + 1)):
                    raise ValueError("核对结果与范围不一致")
                for row in event["rows"]:
                    if (row["state"] not in log.STATES[2:] or not isinstance(row["items"], list)
                            or not all(isinstance(row[k], str) for k in ("title", "reason"))
                            or any(type(row[k]) is not int or row[k] < 0
                                   for k in ("total", "verified", "missing", "variants"))):
                        raise ValueError("站点核对记录异常")
                    old = self.db.execute("SELECT baseline FROM fact WHERE kind=? AND number=?",
                                          (kind, row["number"])).fetchone()
                    delta = _changes(old[0] if old else None, row)
                    self.db.execute("DELETE FROM candidate WHERE kind=? AND number=?", (kind, row["number"]))
                    self.db.executemany("INSERT INTO candidate VALUES(?,?,?)", (
                        (kind, row["number"], i["post_id"]) for i in row["items"]
                        if i.get("parent_id") or i.get("has_children") or i["status"] == "variant_missing"))
                    self.db.execute("""
                        INSERT INTO fact(kind,number,checked_at,title,state,reason,total,verified,missing,variants,
                                         items,baseline,added,removed,changed)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        ON CONFLICT DO UPDATE SET checked_at=excluded.checked_at, state=excluded.state,
                        title=coalesce(nullif(excluded.title,''),fact.title), reason=excluded.reason,
                        total=excluded.total, verified=excluded.verified, missing=excluded.missing,
                        variants=excluded.variants, items=excluded.items, baseline=excluded.baseline,
                        added=excluded.added, removed=excluded.removed, changed=excluded.changed""",
                        (kind, row["number"], time, row["title"], row["state"], row["reason"], row["total"],
                         row["verified"], row["missing"], row["variants"], log.encode(row["items"]), *delta))
            else:
                self.manual[kind] = log.combine(self.manual[kind], a, b, remove=action == "reset_checked")
            if action != "decision":
                self.latest[kind] = (b, time)
        self.events.append({key: event[key] for key in ("time", "summary", "action", "kind")})

    def refresh(self, files, *, verify=False):
        # Unchanged prefixes are never replayed, even when the last segment grows.
        for i, entry in enumerate(files):
            if not verify and i < len(self.files) and entry == self.files[i]:
                continue
            raw = log.read(entry[0])
            digest = log.digest(raw)
            if i < len(self.hashes) and digest == self.hashes[i]:
                continue
            events = log.decode(raw, i + 1, self.hashes[i - 1] if i else "")
            offset = 0
            if i < len(self.hashes):
                if i != len(self.hashes) - 1 or events[:len(self.tail)] != self.tail:
                    return False
                offset = len(self.tail)
            for event in events[offset:]:
                self.project(event)
            self.tail = events
            self.hashes[i:] = [digest]
        self.files = files
        return True

    def bind(self, listing):
        if self.album_revision == listing["revision"]:
            return
        rows = listing["albums"]
        owners = defaultdict(dict)
        posts = Counter()
        pools = set()
        linked = set()
        for album in rows:
            for source in album["sources"]:
                if source["platform"] != log.SITE or source["kind"] not in log.KINDS:
                    continue
                kind, n = source["kind"], int(source["externalId"])
                if kind == "pool":
                    linked.add(album["id"])
                    pools.add(n)
                owners[kind, n][album["id"]] = album
            for version in album["variants"]:
                for value in version["yandePostIds"]:
                    n = int(value)
                    posts[n] += 1
                    owners["post", n][album["id"]] = album
        self.db.execute("DELETE FROM owned")
        self.db.executemany("INSERT INTO owned VALUES(?,?,?,?)", (
            (k, n, _display_title(next(iter(group.values()))), int(n in (posts if k == "post" else pools)))
            for (k, n), group in owners.items()))
        self.owners = owners
        self.albums = rows
        self.album_revision = listing["revision"]
        self.counts = dict(albums=len(rows), pools=len(pools), unique_posts=len(posts),
                           duplicate_ids=sum(v > 1 for v in posts.values()),
                           highest_recorded_post=max(posts, default=None), unlinked=len(rows)-len(linked),
                           files=sum(v["imageCount"] or 0 for album in rows for v in album["variants"]))

    @property
    def stamp(self):
        return self.folder, self.album_revision, tuple(self.hashes)

    def calculate(self):
        self.ranges, self.progress = {}, {}
        for kind in log.KINDS:
            # Only explicit ranges and successfully inspected IDs count as coverage.
            ranges = self.manual[kind].copy()
            first = self.db.execute("SELECT min(number) FROM resources WHERE kind=?", (kind,)).fetchone()[0]
            skip = set()
            for n, state, decision in self.db.execute(
                    "SELECT number,state,decision FROM fact WHERE kind=? ORDER BY number", (kind,)):
                if state and state != "failed":
                    ranges.append((n, n))
                if decision in ("ignore", "later"):
                    skip.add(n)
            merged = []
            for a, b in sorted(ranges):
                if merged and a <= merged[-1][1] + 1:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], b))
                else:
                    merged.append((a, b))
            self.ranges[kind] = merged
            if merged:
                first = min(first or merged[0][0], merged[0][0])
            contiguous = merged[0][1] if merged and merged[0][0] == first else None
            cursor = (contiguous + 1) if contiguous else (first or 1)
            for a, b in merged:
                while cursor in skip:
                    cursor += 1
                if a <= cursor <= b:
                    cursor = b + 1
            while cursor in skip:
                cursor += 1
            last, latest = self.latest.get(kind, (None, ""))
            self.progress[kind] = dict(first=first, continuous=contiguous, last=last, latest=latest,
                                       next=cursor if cursor <= log.MAX_ID else None,
                                       checked=sum(b-a+1 for a, b in merged))
        self.db.create_function("covered", 2, self.checked)

    def checked(self, kind, n):
        return any(a <= n <= b for a, b in self.ranges[kind])


def current(*, rebuild=False, verify=False):
    """Caller holds _LOCK; no network requests are made under the index lock."""
    global _current
    folder = log.root()
    files = log.pages(folder)
    old = _current
    try:
        if rebuild or not old or old.folder != folder or len(old.files) > len(files):
            _current = Index(folder)
        idx = _current
        previous = idx.stamp
        if not idx.refresh(files, verify=verify):
            idx = _current = Index(folder)
            idx.refresh(files)
        idx.bind(albums.list_albums({}))
        if previous != idx.stamp or old is not idx:
            idx.calculate()
        return idx
    except (KeyError, TypeError, AttributeError, OverflowError, sqlite3.Error) as exc:
        _current = None
        raise ValueError("站点记录结构不兼容，请检查数据仓后重建索引") from exc
    except Exception:
        _current = None
        raise
    finally:
        if old is not None and old is not _current:
            old.db.close()
