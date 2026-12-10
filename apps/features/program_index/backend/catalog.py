"""Local SQLite catalog. Each refresh publishes one complete snapshot."""

from __future__ import annotations

import json
import ntpath
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from opendesk_worker.protocol import ProtocolError

from . import app_versions, discovery, icons


_RULES = {
    "开发工具": r"visual studio|vscode|pycharm|intellij|jetbrains|android studio|cmake|git bash|git gui|python|node\.js|windows terminal|powershell|开发工具",
    "网页浏览": r"google chrome|chrome\.exe|msedge|microsoft edge|firefox|brave browser|vivaldi|浏览器",
    "办公学习": r"microsoft (office|word|excel|powerpoint|onenote|outlook)|winword|excel\.exe|powerpnt|libreoffice|wps office|obsidian|notion|办公",
    "影音图像": r"photoshop|illustrator|premiere|lightroom|audacity|blender|inkscape|gimp|vlc|potplayer|davinci resolve|obs studio|spotify|网易云音乐|播放器|剪辑",
    "社交通讯": r"wechat|weixin|微信|腾讯qq|qq\.exe|dingtalk|钉钉|飞书|feishu|telegram|discord|slack|microsoft teams|zoom\.exe",
    "游戏娱乐": r"steamapps|steam\.exe|epic games|battle\.net|xbox|\\games\\|游戏",
    "系统工具": r"\\windows\\(system32|syswow64)\\|windows tools|windows security|control panel|任务管理器|控制面板|系统工具|windows 工具",
}
_PATTERNS = [(name, re.compile(pattern, re.IGNORECASE)) for name, pattern in _RULES.items()]
_UNINSTALL_CATEGORY = "卸载程序"
_UNINSTALL_PATTERN = re.compile(
    r"卸载|反安装|uninstall|(?<![a-z0-9])uninst(?![a-z])|(?<![a-z0-9])unins\d+|(?<![a-z0-9])unwise(?:32|64)?(?![a-z0-9])",
    re.IGNORECASE,
)
_DEFAULT_CATEGORY = "未分类"
_CATEGORIES = (*_RULES, _UNINSTALL_CATEGORY, _DEFAULT_CATEGORY)
_MAX_ICON_CACHE_ENTRIES = 4096
_INSTALLATIONS = " FROM program_families f JOIN programs ON programs.id = f.program_id"
_INSTALL_ORDER = " ORDER BY f.version_sort DESC, programs.target COLLATE NOCASE, programs.id"


def automatic_category(name: str, target: str) -> str:
    # Uninstaller entries often contain the product name or live in system/app folders,
    # so classify explicit uninstaller names and executable basenames first.
    basename = ntpath.basename(target) if target else ""
    if _UNINSTALL_PATTERN.search(name) or _UNINSTALL_PATTERN.search(basename):
        return _UNINSTALL_CATEGORY
    # Prefer the program's own name before matching its installation folder.
    for field in (name, target):
        for category, pattern in _PATTERNS:
            if pattern.search(field):
                return category
    return _DEFAULT_CATEGORY


def display_text(value, max_bytes):
    # JSON can escape one control character as six bytes. A normal Windows path
    # fits the 100 KiB display budget; keep the exact path in the private record.
    if len(value) * 6 <= max_bytes or len(json.dumps(value, ensure_ascii=False).encode("utf-8")) <= max_bytes:
        return value
    return value[:max_bytes // 6 - 1] + "…"


class Catalog:
    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / "catalog.sqlite3"
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0 and not db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                db.execute("CREATE TABLE snapshot (revision INTEGER, updated_at TEXT, item_count INTEGER NOT NULL, warnings TEXT NOT NULL)")
                db.execute("INSERT INTO snapshot VALUES (0, NULL, 0, '[]')")
                db.execute("CREATE TABLE roots (position INTEGER PRIMARY KEY, path TEXT NOT NULL)")
                db.execute("CREATE TABLE overrides (id TEXT PRIMARY KEY, category TEXT NOT NULL)")
                db.execute("""CREATE TABLE programs (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, target TEXT NOT NULL, sources TEXT NOT NULL,
                    auto_category TEXT NOT NULL, category TEXT NOT NULL, search_text TEXT NOT NULL
                )""")
                db.execute("CREATE INDEX program_categories ON programs(category)")
                db.execute("CREATE INDEX program_names ON programs(search_text, id)")
                db.execute("PRAGMA user_version = 1")
            elif version != 1:
                raise ProtocolError("INDEX_SCHEMA", "索引格式不兼容，请使用兼容的程序索引版本。")
            else:
                self._metadata(db)
            # Auxiliary tables preserve schema 1 compatibility with existing catalogs.
            db.execute("CREATE TABLE IF NOT EXISTS icon_sources (id TEXT PRIMARY KEY, source TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS icon_cache (cache_key TEXT PRIMARY KEY, data_url TEXT)")
            db.execute("""CREATE TABLE IF NOT EXISTS launch_entries (
                program_id TEXT NOT NULL, position INTEGER NOT NULL, id TEXT NOT NULL, record TEXT NOT NULL,
                PRIMARY KEY(program_id, position), UNIQUE(program_id, id)
            )""")
            # Older workers also DELETE programs before publishing. Their next refresh
            # must invalidate our entry locations, even if a program ID is reused.
            db.execute("""CREATE TRIGGER IF NOT EXISTS forget_launch_entries AFTER DELETE ON programs
                          BEGIN DELETE FROM launch_entries WHERE program_id = OLD.id; END""")
            db.execute("CREATE TABLE IF NOT EXISTS category_decisions (program_id TEXT PRIMARY KEY)")
            db.execute("""CREATE TABLE IF NOT EXISTS program_families (
                program_id TEXT PRIMARY KEY, family_id TEXT NOT NULL, family_name TEXT NOT NULL,
                version_label TEXT NOT NULL, version_sort TEXT NOT NULL
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS family_versions ON program_families(family_id, version_sort DESC)")
            # A schema-1 worker can still replace the public programs table. Its
            # installations remain individually accessible until the next full scan.
            db.execute("""CREATE TRIGGER IF NOT EXISTS remove_program_family AFTER DELETE ON programs
                          BEGIN DELETE FROM program_families WHERE program_id = OLD.id; END""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS initialize_program_family AFTER INSERT ON programs
                          BEGIN INSERT INTO program_families VALUES (NEW.id, NEW.id, NEW.name, '', ''); END""")
            db.execute("""INSERT INTO program_families SELECT id, id, name, '', '' FROM programs
                          WHERE NOT EXISTS (SELECT 1 FROM program_families f WHERE f.program_id = programs.id)""")
            db.commit()
            db.execute("PRAGMA journal_mode = WAL")

    def connect(self):
        db = sqlite3.connect(self.path, timeout=0.8)
        db.row_factory = sqlite3.Row
        # Keep staging, sort data and SQLite statement journals off the system
        # temp directory. The persistent catalog and WAL stay in the module data root.
        db.execute("PRAGMA temp_store = MEMORY")
        return db

    @staticmethod
    def _metadata(db):
        rows = db.execute("SELECT revision, updated_at, item_count, warnings FROM snapshot").fetchall()
        if len(rows) != 1:
            raise ProtocolError("INDEX_STORAGE", "索引状态损坏，请检查或恢复本地数据。")
        return rows[0]

    def summary(self):
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            row = self._metadata(db)
            roots = [r[0] for r in db.execute("SELECT path FROM roots ORDER BY position")]
            warnings = json.loads(row["warnings"])
            if not isinstance(warnings, list) or not all(isinstance(item, str) for item in warnings):
                raise ValueError("Invalid stored warnings")
            families = db.execute("SELECT count(DISTINCT family_id) FROM program_families").fetchone()[0]
            return row["revision"], {
                "count": row["item_count"], "familyCount": families,
                "updatedAt": row["updated_at"], "warnings": warnings, "roots": roots,
            }

    def set_roots(self, roots):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM roots")
            db.executemany("INSERT INTO roots VALUES (?, ?)", enumerate(roots))
            db.execute("UPDATE snapshot SET revision = revision + 1")

    def replace(self, revision, entries, warnings, cancel, publish):
        def check_cancel():
            if cancel.is_set():
                raise discovery.ScanCancelled()

        def incoming_programs():
            for program in entries:
                check_cancel()
                name, target = program["name"], program["target"]
                info = app_versions.describe_installation(program)
                terms = [name, target, *program.get("aliases", ()), info["familyName"], info["versionLabel"]]
                for entry in program.get("entries", ()):
                    terms.extend((entry["name"], entry["location"]))
                search = "\n".join(dict.fromkeys(term.casefold() for term in terms))
                yield (program["id"], name, target, json.dumps(program["sources"]),
                       automatic_category(name, target), search, program.get("iconSource") or "",
                       info["familyKey"], info["familyName"], info["versionLabel"], info["versionSort"])

        def incoming_entries():
            for program in entries:
                for position, entry in enumerate(program.get("entries", ())):
                    check_cancel()
                    yield program["id"], position, entry["id"], json.dumps(entry, ensure_ascii=False)

        def old_ids():
            for program in entries:
                for rank, old_id in enumerate(dict.fromkeys(program.get("legacyIds", ()))):
                    check_cancel()
                    if old_id != program["id"]:
                        yield program["id"], rank, old_id

        with closing(self.connect()) as db, db:
            # Prepare in a private staging table. Other readers and category editors
            # continue using the previous snapshot while paths are classified.
            db.execute("""CREATE TEMP TABLE incoming (id, name, target, sources, auto_category, search_text, icon_source,
                          family_id, family_name, version_label, version_sort)""")
            db.executemany("INSERT INTO incoming VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", incoming_programs())
            db.execute("CREATE TEMP TABLE entry_stage (program_id, position, id, record)")
            db.executemany("INSERT INTO entry_stage VALUES (?, ?, ?, ?)", incoming_entries())
            db.execute("CREATE TEMP TABLE legacy (program_id, rank, old_id)")
            db.executemany("INSERT INTO legacy VALUES (?, ?, ?)", old_ids())
            db.commit()
            check_cancel()
            db.execute("BEGIN IMMEDIATE")
            if self._metadata(db)["revision"] != revision:
                raise ProtocolError("INDEX_CHANGED", "其他窗口已更新扫描目录或索引，请重新扫描。")
            db.set_progress_handler(lambda: int(cancel.is_set()), 5000)
            try:
                conflicts = self._inherit_categories(db)
                if conflicts:
                    warnings = [*warnings, f"{conflicts} 个程序合并前有多个手动分类。优先保留程序原分类，其次按入口优先级继承；可在卡片中调整。"]
                db.execute("DELETE FROM programs")
                db.execute("""INSERT INTO programs
                    SELECT i.id, name, target, sources, auto_category, coalesce(o.category, auto_category), search_text
                    FROM incoming i LEFT JOIN overrides o ON o.id = i.id""")
                db.execute("""INSERT OR REPLACE INTO program_families
                              SELECT id, family_id, family_name, version_label, version_sort FROM incoming
                              WHERE family_id != id OR family_name != name OR version_label != '' OR version_sort != ''""")
                db.execute("INSERT INTO launch_entries SELECT program_id, position, id, record FROM entry_stage")
                db.execute("DELETE FROM icon_sources")
                db.execute("INSERT INTO icon_sources SELECT id, icon_source FROM incoming WHERE icon_source != ''")
                db.execute("UPDATE snapshot SET revision = revision + 1, updated_at = ?, item_count = ?, warnings = ?",
                           (datetime.now(timezone.utc).isoformat(), len(entries), json.dumps(warnings, ensure_ascii=False)))
            except sqlite3.OperationalError:
                check_cancel()
                raise
            finally:
                db.set_progress_handler(None, 0)
            publish(db)

    @staticmethod
    def _inherit_categories(db):
        # Leave old overrides intact for packages which distinguish argument variants.
        # A canonical override wins. Otherwise inherit the first ranked old override
        # once, so resetting a group to its automatic category survives future scans.
        groups = {}
        for row in db.execute("""SELECT l.program_id, o.category, c.category AS current
                FROM legacy l JOIN overrides o ON o.id = l.old_id
                LEFT JOIN overrides c ON c.id = l.program_id
                WHERE NOT EXISTS (SELECT 1 FROM category_decisions d WHERE d.program_id = l.program_id)
                ORDER BY l.program_id, l.rank, l.old_id"""):
            choices = groups.setdefault(row["program_id"], [])
            if not choices and row["current"] is not None:
                choices.append(row["current"])
            choices.append(row["category"])
        db.executemany("INSERT OR IGNORE INTO overrides VALUES (?, ?)", ((key, values[0]) for key, values in groups.items()))
        db.executemany("INSERT INTO category_decisions VALUES (?)", ((key,) for key in groups))
        return sum(len(set(values)) > 1 for values in groups.values())

    @staticmethod
    def _filter(search, category, source):
        filters = []
        arguments = []
        for term in search.casefold().split():
            filters.append("instr(programs.search_text, ?) > 0")
            arguments.append(term)
        if category:
            filters.append("programs.category = ?")
            arguments.append(category)
        if source:
            filters.append("instr(programs.sources, ?) > 0")
            arguments.append(json.dumps(source))
        return " WHERE " + (" AND ".join(filters) if filters else "1"), arguments

    def query(self, search, category, source, offset, limit):
        where, arguments = self._filter(search, category, source)
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            counts = dict.fromkeys(_CATEGORIES, 0)
            counts.update(db.execute("SELECT category, count(*) FROM programs GROUP BY category"))
            total = db.execute("SELECT count(*) FROM programs" + where, arguments).fetchone()[0]
            ids = [r[0] for r in db.execute("SELECT id FROM programs" + where +
                   " ORDER BY search_text, id LIMIT ? OFFSET ?", [*arguments, limit, offset])]
            items = self._program_items(db, ids)
        return {"items": items, "total": total,
                "categories": [{"name": name, "count": count} for name, count in counts.items()]}

    def families(self, search, category, source, offset, limit):
        where, args = self._filter(search, category, source)
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            counts = dict.fromkeys(_CATEGORIES, 0)
            counts.update(db.execute("SELECT programs.category, count(DISTINCT f.family_id)" + _INSTALLATIONS +
                                     " GROUP BY programs.category"))
            total = db.execute("SELECT count(DISTINCT f.family_id)" + _INSTALLATIONS + where, args).fetchone()[0]
            groups = db.execute("SELECT f.family_id, min(f.family_name) AS name, count(*) AS matched" +
                                _INSTALLATIONS + where + """ GROUP BY f.family_id
                                ORDER BY name COLLATE NOCASE, f.family_id LIMIT ? OFFSET ?""",
                                [*args, limit, offset]).fetchall()
            # Only resolve icons and summarize entries for the representatives on this page.
            ids = []
            items = []
            for group in groups:
                family_id = group["family_id"]
                count, versions = db.execute("""SELECT count(*), count(DISTINCT nullif(version_label, ''))
                                                FROM program_families WHERE family_id = ?""", (family_id,)).fetchone()
                first = db.execute("SELECT programs.id" + _INSTALLATIONS + where + " AND f.family_id = ?" +
                                   _INSTALL_ORDER + " LIMIT 1", [*args, family_id]).fetchone()[0]
                ids.append(first)
                items.append({"id": family_id, "name": display_text(group["name"], 2048),
                              "installationCount": count, "knownVersionCount": versions, "matchedCount": group["matched"]})
            for item, program in zip(items, self._program_items(db, ids)):
                item["representative"] = program
        return {"items": items, "total": total,
                "categories": [{"name": name, "count": count} for name, count in counts.items()]}

    def installations(self, family_id, search, category, source, offset, limit):
        where, args = self._filter(search, category, source)
        selection = _INSTALLATIONS + where + " AND f.family_id = ?"
        args.append(family_id)
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            total = db.execute("SELECT count(*)" + selection, args).fetchone()[0]
            ids = [r[0] for r in db.execute("SELECT programs.id" + selection + _INSTALL_ORDER +
                                            " LIMIT ? OFFSET ?", [*args, limit, offset])]
            return {"total": total, "items": self._program_items(db, ids)}

    @staticmethod
    def _program_items(db, ids):
        if not ids:
            return []
        placeholders = ",".join("?" for _ in ids)
        by_id = {}
        rows = db.execute(f"""SELECT programs.id, programs.name, programs.target, programs.sources, programs.category,
                EXISTS(SELECT 1 FROM overrides o WHERE o.id = programs.id) AS manual,
                (SELECT count(*) FROM launch_entries e WHERE e.program_id = programs.id) AS entry_count,
                (SELECT e.id FROM launch_entries e WHERE e.program_id = programs.id AND e.position = 0) AS default_entry,
                coalesce(s.source, '') AS icon_source, f.version_label
                FROM programs JOIN program_families f ON f.program_id = programs.id
                LEFT JOIN icon_sources s ON s.id = programs.id WHERE programs.id IN ({placeholders})""", ids).fetchall()
        drives = discovery.local_drives()
        keys_by_id = {row["id"]: icons.resolve_candidates(row["icon_source"], row["target"], drives)[0] for row in rows}
        keys = list({key for key in keys_by_id.values() if key is not None})
        cached = {}
        if keys:
            marks = ",".join("?" for _ in keys)
            cached.update(db.execute(f"SELECT cache_key, data_url FROM icon_cache WHERE cache_key IN ({marks})", keys))
        for row in rows:
            key = keys_by_id[row["id"]]
            by_id[row["id"]] = {
                "id": row["id"],
                "name": display_text(row["name"], 2048),
                "target": display_text(row["target"], 100 * 1024),
                "sources": json.loads(row["sources"]),
                "category": row["category"],
                "manual": bool(row["manual"]),
                "icon": cached.get(key),
                "iconPending": key is not None and key not in cached,
                "versionLabel": display_text(row["version_label"], 512),
                "entryCount": row["entry_count"],
                "defaultEntryId": row["default_entry"],
            }
        return [by_id[program_id] for program_id in ids]

    def entries(self, program_id, offset, limit):
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            if not db.execute("SELECT 1 FROM programs WHERE id = ?", (program_id,)).fetchone():
                raise ProtocolError("PROGRAM_MISSING", "此程序已不在索引中，请刷新列表。")
            total = db.execute("SELECT count(*) FROM launch_entries WHERE program_id = ?", (program_id,)).fetchone()[0]
            rows = db.execute("""SELECT record FROM launch_entries WHERE program_id = ?
                                 ORDER BY position LIMIT ? OFFSET ?""", (program_id, limit, offset))
            items = []
            for row in rows:
                record = json.loads(row[0])
                items.append({"id": record["id"], "name": display_text(record["name"], 2048), "kind": record["kind"],
                              "path": display_text(record["location"], 100 * 1024), "sources": record["sources"]})
        return {"total": total, "items": items}

    def launch_record(self, program_id, entry_id):
        with closing(self.connect()) as db:
            row = db.execute("""SELECT e.record, p.id, p.name, p.target, f.family_id, f.version_label
                                FROM launch_entries e JOIN programs p ON p.id = e.program_id
                                JOIN program_families f ON f.program_id = p.id
                                WHERE e.program_id = ? AND e.id = ?""", (program_id, entry_id)).fetchone()
        if row is None:
            raise ProtocolError("ENTRY_MISSING", "此启动入口不在当前程序的索引中，请刷新后重试。")
        record = json.loads(row["record"])
        if row["version_label"]:
            record["installation"] = {"id": row["id"], "name": row["name"], "target": row["target"],
                                      "familyKey": row["family_id"], "versionLabel": row["version_label"]}
        return record

    def resolve_icons(self, entry_ids: list[str], budget_seconds: float = 4.5) -> dict[str, str | None]:
        if not entry_ids:
            return {}
        placeholders = ",".join("?" for _ in entry_ids)
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            rows = db.execute(
                f"""SELECT p.id, p.target, coalesce(s.source, '') AS icon_source
                    FROM programs p LEFT JOIN icon_sources s ON s.id = p.id
                    WHERE p.id IN ({placeholders})""",
                entry_ids,
            ).fetchall()
            drives = discovery.local_drives()
            plan: list[tuple[str, str | None, list[tuple[str, str]]]] = []
            unique_keys: list[str] = []
            seen_keys: set[str] = set()
            for row in rows:
                primary_key, candidates = icons.resolve_candidates(row["icon_source"], row["target"], drives)
                plan.append((row["id"], primary_key, candidates))
                if primary_key is not None and primary_key not in seen_keys:
                    seen_keys.add(primary_key)
                    unique_keys.append(primary_key)
            cached: dict[str, str | None] = {}
            if unique_keys:
                key_placeholders = ",".join("?" for _ in unique_keys)
                for cache_row in db.execute(
                    f"SELECT cache_key, data_url FROM icon_cache WHERE cache_key IN ({key_placeholders})",
                    unique_keys,
                ):
                    cached[cache_row["cache_key"]] = cache_row["data_url"]

        extracted: dict[str, str | None] = {}
        started = time.monotonic()
        pending_keys: list[tuple[str, list[tuple[str, str]]]] = []
        queued: set[str] = set()
        for _entry_id, primary_key, candidates in plan:
            if primary_key is not None and primary_key not in cached and primary_key not in queued:
                queued.add(primary_key)
                pending_keys.append((primary_key, candidates))

        if pending_keys:
            with icons.IconSession() as session:
                for index, (primary_key, candidates) in enumerate(pending_keys):
                    if index > 0 and (time.monotonic() - started) >= budget_seconds:
                        break
                    extracted[primary_key] = session.extract(candidates)

        if extracted:
            with closing(self.connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                db.executemany(
                    "INSERT INTO icon_cache (cache_key, data_url) VALUES (?, ?) "
                    "ON CONFLICT(cache_key) DO UPDATE SET data_url = excluded.data_url",
                    extracted.items(),
                )
                count = db.execute("SELECT count(*) FROM icon_cache").fetchone()[0]
                if count > _MAX_ICON_CACHE_ENTRIES:
                    db.execute(
                        "DELETE FROM icon_cache WHERE rowid IN ("
                        "SELECT rowid FROM icon_cache ORDER BY rowid ASC LIMIT ?)",
                        (count - _MAX_ICON_CACHE_ENTRIES,),
                    )

        resolved: dict[str, str | None] = {}
        for entry_id, primary_key, _candidates in plan:
            if primary_key is None:
                resolved[entry_id] = None
            elif primary_key in cached:
                resolved[entry_id] = cached[primary_key]
            elif primary_key in extracted:
                resolved[entry_id] = extracted[primary_key]
        return resolved

    def categorize(self, entry_id, category):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT auto_category FROM programs WHERE id = ?", (entry_id,)).fetchone()
            if row is None:
                raise ProtocolError("PROGRAM_MISSING", "此程序已不在索引中，请刷新列表。")
            # Before the first grouped refresh these can still be legacy IDs.
            if db.execute("SELECT 1 FROM launch_entries WHERE program_id = ? LIMIT 1", (entry_id,)).fetchone():
                db.execute("INSERT OR IGNORE INTO category_decisions VALUES (?)", (entry_id,))
            if category is None:
                db.execute("DELETE FROM overrides WHERE id = ?", (entry_id,))
            else:
                if not db.execute("SELECT 1 FROM overrides WHERE category = ? LIMIT 1", (category,)).fetchone():
                    if db.execute("SELECT count(DISTINCT category) FROM overrides").fetchone()[0] >= 512:
                        raise ProtocolError("CATEGORY_LIMIT", "手动类别已达 512 个，请复用现有类别。")
                db.execute("INSERT INTO overrides VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET category = excluded.category",
                           (entry_id, category))
            effective = category or row[0]
            db.execute("UPDATE programs SET category = ? WHERE id = ?", (effective, entry_id))
        return {"category": effective, "manual": category is not None}
