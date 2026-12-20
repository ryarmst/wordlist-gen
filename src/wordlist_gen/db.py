"""SQLite pattern database, JSON/YAML pack sync, and validation."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from wordlist_gen.dsl import validate_template
from wordlist_gen.models import (
    TIER_ORDER,
    VALID_CONTEXTS,
    VALID_STYLES,
    PatternRecord,
    Technology,
    WeightedValue,
)
from wordlist_gen.slots import DYNAMIC_SLOT_NAMES, load_wordlists_bridge

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS technologies (
    slug            TEXT PRIMARY KEY,
    category        TEXT NOT NULL,
    case_sensitive  INTEGER NOT NULL DEFAULT 0,
    default_style   TEXT NOT NULL DEFAULT 'any',
    implies_json    TEXT NOT NULL DEFAULT '[]',
    description     TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS slot_values (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    slot_name       TEXT NOT NULL,
    value           TEXT NOT NULL,
    weight          REAL NOT NULL DEFAULT 1.0,
    min_tier        TEXT NOT NULL DEFAULT 'small',
    tech_slug       TEXT NOT NULL DEFAULT 'universal',
    source          TEXT NOT NULL DEFAULT 'builtin',
    UNIQUE(slot_name, value, tech_slug)
);

CREATE TABLE IF NOT EXISTS patterns (
    id              TEXT PRIMARY KEY,
    context         TEXT NOT NULL,
    category        TEXT NOT NULL,
    style           TEXT NOT NULL DEFAULT 'any',
    template        TEXT NOT NULL,
    base_weight     REAL NOT NULL DEFAULT 0.5,
    min_tier        TEXT NOT NULL DEFAULT 'small',
    source          TEXT NOT NULL DEFAULT 'builtin',
    enabled         INTEGER NOT NULL DEFAULT 1,
    description     TEXT NOT NULL DEFAULT '',
    example         TEXT NOT NULL DEFAULT '',
    tags_json       TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS pattern_tech (
    pattern_id      TEXT NOT NULL REFERENCES patterns(id) ON DELETE CASCADE,
    tech_slug       TEXT NOT NULL REFERENCES technologies(slug) ON DELETE CASCADE,
    weight_boost    REAL NOT NULL DEFAULT 1.0,
    PRIMARY KEY (pattern_id, tech_slug)
);

CREATE TABLE IF NOT EXISTS pattern_telemetry (
    pattern_id      TEXT PRIMARY KEY REFERENCES patterns(id) ON DELETE CASCADE,
    times_generated INTEGER NOT NULL DEFAULT 0,
    times_tested    INTEGER NOT NULL DEFAULT 0,
    true_positives  INTEGER NOT NULL DEFAULT 0,
    last_hit_at     TEXT
);

CREATE INDEX IF NOT EXISTS ix_patterns_ctx_tier ON patterns(context, min_tier, enabled);
CREATE INDEX IF NOT EXISTS ix_slot_values_lookup ON slot_values(slot_name, tech_slug, min_tier);
CREATE INDEX IF NOT EXISTS ix_pattern_tech_slug ON pattern_tech(tech_slug);
"""


def get_project_root() -> Path:
    env_home = os.environ.get("WORDLIST_GEN_HOME")
    if env_home:
        return Path(env_home).expanduser().resolve()
    return Path(__file__).resolve().parents[2]


def get_default_patterns_dir() -> Path:
    return get_project_root() / "patterns"


def get_default_db_path() -> Path:
    return get_project_root() / "data" / "patterns.db"


def get_default_wordlists_root() -> Path:
    env_wl = os.environ.get("WORDLISTS_REPO")
    if env_wl:
        return Path(env_wl).expanduser().resolve()
    return get_project_root().parent / "wordlists"


def _load_pack_file(path: Path) -> Any:
    suffix = path.suffix.lower()
    text = path.read_text(encoding="utf-8")
    if suffix == ".json":
        return json.loads(text)
    if suffix in (".yaml", ".yml"):
        try:
            import yaml  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                f"Cannot load YAML pack {path.name}: PyYAML is not installed"
            ) from exc
        return yaml.safe_load(text)
    raise ValueError(f"Unsupported pattern pack format: {path}")


def _iter_pack_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    files: list[Path] = []
    for ext in ("*.json", "*.yaml", "*.yml"):
        files.extend(directory.glob(ext))
    return sorted(files)


class PatternDB:
    """SQLite-backed pattern, technology, slot, and telemetry store."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or get_default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA_SQL)
        self._migrate_schema()

    def _migrate_schema(self) -> None:
        cols = {
            r["name"] for r in self.conn.execute("PRAGMA table_info(patterns)").fetchall()
        }
        if "tags_json" not in cols:
            with self.conn:
                self.conn.execute(
                    "ALTER TABLE patterns ADD COLUMN tags_json TEXT NOT NULL DEFAULT '[]'"
                )

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> PatternDB:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def is_empty(self) -> bool:
        row = self.conn.execute("SELECT COUNT(*) AS cnt FROM patterns").fetchone()
        return int(row["cnt"]) == 0

    def ensure_initialized(self, patterns_dir: Path | None = None) -> bool:
        """Auto-sync source packs if the database has no patterns yet."""
        if self.is_empty():
            pdir = patterns_dir or get_default_patterns_dir()
            if pdir.is_dir():
                self.sync_packs(pdir)
                return True
        return False

    # ------------------------------------------------------------------
    # Syncing from source packs & ~/projects/wordlists
    # ------------------------------------------------------------------
    def sync_packs(self, patterns_dir: Path | None = None) -> dict[str, int]:
        """Compile source JSON/YAML packs into SQLite, preserving user items & telemetry."""
        pdir = patterns_dir or get_default_patterns_dir()
        if not pdir.is_dir():
            raise FileNotFoundError(f"Patterns directory not found: {pdir}")

        counts = {"technologies": 0, "slots": 0, "patterns": 0}
        seen_builtin_patterns: set[str] = set()
        seen_builtin_slots: set[tuple[str, str, str]] = set()

        with self.conn:
            # 1. Technologies
            tech_file = pdir / "technologies.json"
            if not tech_file.exists():
                for alt in ("technologies.yaml", "technologies.yml"):
                    if (pdir / alt).exists():
                        tech_file = pdir / alt
                        break
            if tech_file.exists():
                tech_data = _load_pack_file(tech_file)
                tech_list = (
                    tech_data.get("technologies", tech_data)
                    if isinstance(tech_data, dict)
                    else tech_data
                )
                for item in tech_list:
                    self.conn.execute(
                        """
                        INSERT INTO technologies (slug, category, case_sensitive, default_style, implies_json, description)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(slug) DO UPDATE SET
                            category = excluded.category,
                            case_sensitive = excluded.case_sensitive,
                            default_style = excluded.default_style,
                            implies_json = excluded.implies_json,
                            description = excluded.description
                        """,
                        (
                            item["slug"],
                            item.get("category", "universal"),
                            1 if item.get("case_sensitive") else 0,
                            item.get("default_style", "any"),
                            json.dumps(item.get("implies", [])),
                            item.get("description", ""),
                        ),
                    )
                    counts["technologies"] += 1

            # Ensure 'universal' always exists
            self.conn.execute(
                """
                INSERT OR IGNORE INTO technologies (slug, category, case_sensitive, default_style, implies_json, description)
                VALUES ('universal', 'universal', 0, 'any', '[]', 'Always active across all targets')
                """
            )

            # 2. Slots
            for slot_file in _iter_pack_files(pdir / "slots"):
                raw = _load_pack_file(slot_file)
                slot_groups = raw.get("slots", {}) if isinstance(raw, dict) else {}
                for slot_name, entries in slot_groups.items():
                    for entry in entries:
                        value = str(entry["value"])
                        weight = float(entry.get("weight", 1.0))
                        min_tier = str(entry.get("min_tier", "small"))
                        tech_slug = str(entry.get("tech", "universal") or "universal")
                        seen_builtin_slots.add((slot_name, value, tech_slug))
                        self.conn.execute(
                            """
                            INSERT INTO slot_values (slot_name, value, weight, min_tier, tech_slug, source)
                            VALUES (?, ?, ?, ?, ?, 'builtin')
                            ON CONFLICT(slot_name, value, tech_slug) DO UPDATE SET
                                weight = excluded.weight,
                                min_tier = excluded.min_tier,
                                source = 'builtin'
                            WHERE slot_values.source != 'user'
                            """,
                            (slot_name, value, weight, min_tier, tech_slug),
                        )
                        counts["slots"] += 1

            # Remove stale builtin slots
            existing_builtin_slots = self.conn.execute(
                "SELECT id, slot_name, value, tech_slug FROM slot_values WHERE source = 'builtin'"
            ).fetchall()
            for row in existing_builtin_slots:
                key = (row["slot_name"], row["value"], row["tech_slug"])
                if key not in seen_builtin_slots:
                    self.conn.execute("DELETE FROM slot_values WHERE id = ?", (row["id"],))

            # 3. Patterns (universal + tech subdirectories)
            pattern_files = _iter_pack_files(pdir / "universal") + _iter_pack_files(
                pdir / "tech"
            )
            for pfile in pattern_files:
                raw = _load_pack_file(pfile)
                default_techs = raw.get("default_techs", ["universal"]) if isinstance(raw, dict) else ["universal"]
                pattern_list = raw.get("patterns", raw) if isinstance(raw, dict) else raw
                for item in pattern_list:
                    pid = str(item["id"])
                    seen_builtin_patterns.add(pid)
                    existing = self.conn.execute(
                        "SELECT enabled, source FROM patterns WHERE id = ?", (pid,)
                    ).fetchone()
                    if existing and existing["source"] == "user":
                        # Do not clobber a user-overridden pattern ID
                        continue
                    enabled = (
                        int(existing["enabled"])
                        if existing is not None
                        else (1 if item.get("enabled", True) else 0)
                    )
                    tags = sorted({str(t).strip().lower() for t in item.get("tags", []) if str(t).strip()})
                    self.conn.execute(
                        """
                        INSERT INTO patterns (id, context, category, style, template, base_weight, min_tier, source, enabled, description, example, tags_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?, 'builtin', ?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            context = excluded.context,
                            category = excluded.category,
                            style = excluded.style,
                            template = excluded.template,
                            base_weight = excluded.base_weight,
                            min_tier = excluded.min_tier,
                            enabled = excluded.enabled,
                            description = excluded.description,
                            example = excluded.example,
                            tags_json = excluded.tags_json
                        """,
                        (
                            pid,
                            str(item["context"]),
                            str(item.get("category", "general")),
                            str(item.get("style", "any")),
                            str(item["template"]),
                            float(item.get("base_weight", 0.7)),
                            str(item.get("min_tier", "small")),
                            enabled,
                            str(item.get("description", "")),
                            str(item.get("example", "")),
                            json.dumps(tags),
                        ),
                    )
                    self.conn.execute("DELETE FROM pattern_tech WHERE pattern_id = ?", (pid,))
                    tech_specs = item.get("techs", default_techs)
                    for tspec in tech_specs:
                        if isinstance(tspec, str):
                            tslug, boost = tspec, 1.0
                        else:
                            tslug = str(tspec["slug"])
                            boost = float(tspec.get("boost", 1.0))
                        self.conn.execute(
                            """
                            INSERT OR REPLACE INTO pattern_tech (pattern_id, tech_slug, weight_boost)
                            VALUES (?, ?, ?)
                            """,
                            (pid, tslug, boost),
                        )
                    counts["patterns"] += 1

            # Remove stale builtin patterns
            existing_builtins = self.conn.execute(
                "SELECT id FROM patterns WHERE source = 'builtin'"
            ).fetchall()
            for row in existing_builtins:
                if row["id"] not in seen_builtin_patterns:
                    self.conn.execute("DELETE FROM patterns WHERE id = ?", (row["id"],))

        return counts

    def sync_wordlists_bridge(self, wordlists_root: Path | None = None) -> int:
        """Import reusable tech extensions & AEM selectors from ~/projects/wordlists."""
        wl_root = wordlists_root or get_default_wordlists_root()
        rows = load_wordlists_bridge(wl_root)
        inserted = 0
        with self.conn:
            self.conn.execute("DELETE FROM slot_values WHERE source = 'wordlists-bridge'")
            for item in rows:
                cur = self.conn.execute(
                    """
                    INSERT OR IGNORE INTO slot_values (slot_name, value, weight, min_tier, tech_slug, source)
                    VALUES (?, ?, ?, ?, ?, 'wordlists-bridge')
                    """,
                    (
                        item["slot_name"],
                        item["value"],
                        item["weight"],
                        item["min_tier"],
                        item["tech_slug"],
                    ),
                )
                if cur.rowcount > 0:
                    inserted += 1
        return inserted

    # ------------------------------------------------------------------
    # Queries: Technologies, Slots, Patterns
    # ------------------------------------------------------------------
    def list_technologies(self) -> list[Technology]:
        rows = self.conn.execute(
            "SELECT slug, category, case_sensitive, default_style, implies_json, description "
            "FROM technologies ORDER BY CASE WHEN slug='universal' THEN 0 ELSE 1 END, category, slug"
        ).fetchall()
        out: list[Technology] = []
        for r in rows:
            implies = tuple(json.loads(r["implies_json"] or "[]"))
            out.append(
                Technology(
                    slug=r["slug"],
                    category=r["category"],
                    case_sensitive=bool(r["case_sensitive"]),
                    default_style=r["default_style"],
                    implies=implies,
                    description=r["description"],
                )
            )
        return out

    def resolve_technologies(
        self, selected_slugs: list[str]
    ) -> tuple[set[str], set[str], set[str], bool, set[str]]:
        """Expand selected techs via implies_json.

        Returns:
            (direct_slugs, implied_slugs, all_active_slugs, is_case_sensitive, preferred_styles)
        """
        tech_map = {t.slug: t for t in self.list_technologies()}
        direct: set[str] = set()
        implied: set[str] = set()
        queue: list[str] = []

        for raw in selected_slugs:
            slug = raw.strip().lower()
            if not slug or slug == "universal":
                continue
            if slug in tech_map:
                direct.add(slug)
                queue.append(slug)

        visited = set(direct)
        while queue:
            cur = queue.pop(0)
            tech = tech_map.get(cur)
            if not tech:
                continue
            for dep in tech.implies:
                if dep not in visited and dep in tech_map:
                    visited.add(dep)
                    implied.add(dep)
                    queue.append(dep)

        active = {"universal"} | direct | implied
        case_sensitive = any(
            tech_map[s].case_sensitive for s in (direct | implied) if s in tech_map
        )
        preferred_styles = {
            tech_map[s].default_style
            for s in direct
            if s in tech_map and tech_map[s].default_style != "any"
        }
        if not preferred_styles:
            preferred_styles = {
                tech_map[s].default_style
                for s in implied
                if s in tech_map and tech_map[s].default_style != "any"
            }
        return direct, implied, active, case_sensitive, preferred_styles

    def get_slot_values(
        self,
        slot_name: str,
        *,
        active_techs: set[str],
        tier: str = "small",
    ) -> list[WeightedValue]:
        """Fetch sorted weighted slot values filtered by active techs and tier."""
        max_tier_idx = TIER_ORDER.get(tier, 0)
        allowed_tiers = [t for t, idx in TIER_ORDER.items() if idx <= max_tier_idx]
        tech_list = sorted(active_techs)

        t_ph = ",".join("?" for _ in allowed_tiers)
        tech_ph = ",".join("?" for _ in tech_list)

        rows = self.conn.execute(
            f"""
            SELECT value, weight, tech_slug
            FROM slot_values
            WHERE slot_name = ?
              AND min_tier IN ({t_ph})
              AND tech_slug IN ({tech_ph})
            """,
            [slot_name, *allowed_tiers, *tech_list],
        ).fetchall()

        best: dict[str, float] = {}
        for row in rows:
            val = row["value"]
            w = float(row["weight"])
            # Slightly prefer tech-specific slot entries over universal fallbacks
            if row["tech_slug"] != "universal":
                w = min(1.0, w * 1.05)
            prev = best.get(val)
            if prev is None or w > prev:
                best[val] = round(w, 4)

        ordered = sorted(best.items(), key=lambda kv: (-kv[1], kv[0]))
        return [WeightedValue(value=v, weight=w) for v, w in ordered]

    def list_known_slots(self) -> set[str]:
        rows = self.conn.execute("SELECT DISTINCT slot_name FROM slot_values").fetchall()
        db_slots = {r["slot_name"] for r in rows}
        # Also include base prefix before ':' so {verb} validates if verb:crud exists, etc.
        prefixes = {s.split(":", 1)[0] for s in db_slots if ":" in s}
        return set(DYNAMIC_SLOT_NAMES) | db_slots | prefixes

    def list_patterns(
        self,
        *,
        contexts: list[str] | None = None,
        techs: set[str] | None = None,
        categories: list[str] | None = None,
        tags: list[str] | None = None,
        tier: str | None = None,
        enabled_only: bool = False,
        search: str | None = None,
    ) -> list[PatternRecord]:
        """Query patterns with optional filters."""
        clauses: list[str] = ["1=1"]
        params: list[Any] = []

        if contexts:
            ph = ",".join("?" for _ in contexts)
            clauses.append(f"p.context IN ({ph})")
            params.extend(contexts)
        if categories:
            ph = ",".join("?" for _ in categories)
            clauses.append(f"p.category IN ({ph})")
            params.extend(categories)
        if tier is not None:
            max_idx = TIER_ORDER.get(tier, 2)
            allowed = [t for t, idx in TIER_ORDER.items() if idx <= max_idx]
            ph = ",".join("?" for _ in allowed)
            clauses.append(f"p.min_tier IN ({ph})")
            params.extend(allowed)
        if enabled_only:
            clauses.append("p.enabled = 1")
        if search:
            like = f"%{search.lower()}%"
            clauses.append(
                "(LOWER(p.id) LIKE ? OR LOWER(p.template) LIKE ? OR LOWER(p.description) LIKE ? OR LOWER(p.category) LIKE ?)"
            )
            params.extend([like, like, like, like])
        if techs:
            ph = ",".join("?" for _ in techs)
            clauses.append(
                f"EXISTS (SELECT 1 FROM pattern_tech pt WHERE pt.pattern_id = p.id AND pt.tech_slug IN ({ph}))"
            )
            params.extend(sorted(techs))

        sql = f"""
            SELECT p.*,
                   COALESCE(t.times_generated, 0) AS times_generated,
                   COALESCE(t.times_tested, 0) AS times_tested,
                   COALESCE(t.true_positives, 0) AS true_positives
            FROM patterns p
            LEFT JOIN pattern_telemetry t ON t.pattern_id = p.id
            WHERE {' AND '.join(clauses)}
            ORDER BY p.context, p.base_weight DESC, p.id
        """
        rows = self.conn.execute(sql, params).fetchall()
        if not rows:
            return []

        pids = [r["id"] for r in rows]
        pt_ph = ",".join("?" for _ in pids)
        pt_rows = self.conn.execute(
            f"SELECT pattern_id, tech_slug, weight_boost FROM pattern_tech WHERE pattern_id IN ({pt_ph}) ORDER BY tech_slug",
            pids,
        ).fetchall()
        techs_by_pid: dict[str, list[tuple[str, float]]] = {}
        for ptr in pt_rows:
            techs_by_pid.setdefault(ptr["pattern_id"], []).append(
                (ptr["tech_slug"], float(ptr["weight_boost"]))
            )

        wanted_tags = {t.strip().lower() for t in (tags or []) if t.strip()}
        records: list[PatternRecord] = []
        for r in rows:
            row_tags = tuple(json.loads(r["tags_json"] or "[]"))
            if wanted_tags and not (wanted_tags & set(row_tags)):
                continue
            records.append(
                PatternRecord(
                    id=r["id"],
                    context=r["context"],
                    category=r["category"],
                    style=r["style"],
                    template=r["template"],
                    base_weight=float(r["base_weight"]),
                    min_tier=r["min_tier"],
                    source=r["source"],
                    enabled=bool(r["enabled"]),
                    description=r["description"],
                    example=r["example"],
                    techs=tuple(techs_by_pid.get(r["id"], [("universal", 1.0)])),
                    tags=row_tags,
                    times_generated=int(r["times_generated"]),
                    times_tested=int(r["times_tested"]),
                    true_positives=int(r["true_positives"]),
                )
            )
        return records

    def get_pattern(self, pattern_id: str) -> PatternRecord | None:
        rows = self.list_patterns(search=None)
        for rec in rows:
            if rec.id == pattern_id:
                return rec
        return None

    # ------------------------------------------------------------------
    # CRUD for custom/user patterns & toggling
    # ------------------------------------------------------------------
    def add_pattern(
        self,
        *,
        pattern_id: str,
        context: str,
        category: str,
        template: str,
        techs: list[str],
        style: str = "any",
        base_weight: float = 0.85,
        min_tier: str = "small",
        description: str = "",
        example: str = "",
        tags: list[str] | None = None,
    ) -> list[str]:
        """Validate and insert/update a user-defined pattern. Returns list of validation errors (empty on success)."""
        errors: list[str] = []
        if not pattern_id.strip():
            errors.append("Pattern ID cannot be empty")
        if context not in VALID_CONTEXTS:
            errors.append(f"Invalid context {context!r}; expected one of {VALID_CONTEXTS}")
        if style not in VALID_STYLES:
            errors.append(f"Invalid style {style!r}; expected one of {VALID_STYLES}")
        if min_tier not in TIER_ORDER:
            errors.append(f"Invalid tier {min_tier!r}; expected small|medium|large")
        if not (0.0 < base_weight <= 1.0):
            errors.append("Weight must be in (0.0, 1.0]")

        known_slots = self.list_known_slots()
        errors.extend(validate_template(template, known_slots))

        known_techs = {t.slug for t in self.list_technologies()}
        clean_techs = [t.strip().lower() for t in techs if t.strip()] or ["universal"]
        for ts in clean_techs:
            if ts not in known_techs:
                errors.append(f"Unknown technology slug: {ts!r}")

        if errors:
            return errors

        clean_tags = sorted({t.strip().lower() for t in (tags or []) if t.strip()})
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO patterns (id, context, category, style, template, base_weight, min_tier, source, enabled, description, example, tags_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'user', 1, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    context = excluded.context,
                    category = excluded.category,
                    style = excluded.style,
                    template = excluded.template,
                    base_weight = excluded.base_weight,
                    min_tier = excluded.min_tier,
                    source = 'user',
                    enabled = 1,
                    description = excluded.description,
                    example = excluded.example,
                    tags_json = excluded.tags_json
                """,
                (
                    pattern_id.strip(),
                    context,
                    category.strip() or "custom",
                    style,
                    template.strip(),
                    base_weight,
                    min_tier,
                    description.strip(),
                    example.strip(),
                    json.dumps(clean_tags),
                ),
            )
            self.conn.execute("DELETE FROM pattern_tech WHERE pattern_id = ?", (pattern_id.strip(),))
            for ts in clean_techs:
                self.conn.execute(
                    "INSERT INTO pattern_tech (pattern_id, tech_slug, weight_boost) VALUES (?, ?, 1.0)",
                    (pattern_id.strip(), ts),
                )
        return []

    def set_pattern_enabled(self, pattern_id: str, enabled: bool) -> bool:
        with self.conn:
            cur = self.conn.execute(
                "UPDATE patterns SET enabled = ? WHERE id = ?",
                (1 if enabled else 0, pattern_id),
            )
            return cur.rowcount > 0

    def delete_pattern(self, pattern_id: str) -> bool:
        with self.conn:
            cur = self.conn.execute("DELETE FROM patterns WHERE id = ?", (pattern_id,))
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Telemetry & Validation
    # ------------------------------------------------------------------
    def record_telemetry(
        self,
        *,
        generated_counts: dict[str, int] | None = None,
        tested_counts: dict[str, int] | None = None,
        hit_counts: dict[str, int] | None = None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        all_pids = set(generated_counts or {}) | set(tested_counts or {}) | set(hit_counts or {})
        with self.conn:
            for pid in all_pids:
                gen = (generated_counts or {}).get(pid, 0)
                tst = (tested_counts or {}).get(pid, 0)
                hit = (hit_counts or {}).get(pid, 0)
                last_hit = now if hit > 0 else None
                self.conn.execute(
                    """
                    INSERT INTO pattern_telemetry (pattern_id, times_generated, times_tested, true_positives, last_hit_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(pattern_id) DO UPDATE SET
                        times_generated = pattern_telemetry.times_generated + excluded.times_generated,
                        times_tested = pattern_telemetry.times_tested + excluded.times_tested,
                        true_positives = pattern_telemetry.true_positives + excluded.true_positives,
                        last_hit_at = COALESCE(excluded.last_hit_at, pattern_telemetry.last_hit_at)
                    """,
                    (pid, gen, tst, hit, last_hit),
                )

    def stats(self) -> dict[str, Any]:
        pat_total = int(self.conn.execute("SELECT COUNT(*) FROM patterns").fetchone()[0])
        pat_enabled = int(
            self.conn.execute("SELECT COUNT(*) FROM patterns WHERE enabled = 1").fetchone()[0]
        )
        pat_user = int(
            self.conn.execute("SELECT COUNT(*) FROM patterns WHERE source = 'user'").fetchone()[0]
        )
        tech_total = int(self.conn.execute("SELECT COUNT(*) FROM technologies").fetchone()[0])
        slot_total = int(self.conn.execute("SELECT COUNT(*) FROM slot_values").fetchone()[0])
        slot_groups = int(
            self.conn.execute("SELECT COUNT(DISTINCT slot_name) FROM slot_values").fetchone()[0]
        )
        by_context = {
            r["context"]: int(r["cnt"])
            for r in self.conn.execute(
                "SELECT context, COUNT(*) AS cnt FROM patterns GROUP BY context ORDER BY context"
            ).fetchall()
        }
        return {
            "db_path": str(self.db_path),
            "patterns_total": pat_total,
            "patterns_enabled": pat_enabled,
            "patterns_user": pat_user,
            "technologies": tech_total,
            "slot_values": slot_total,
            "slot_groups": slot_groups,
            "by_context": by_context,
        }

    def validate_all(self) -> list[tuple[str, str]]:
        """Validate all patterns in the database. Returns list of (pattern_id, error_msg)."""
        known_slots = self.list_known_slots()
        known_techs = {t.slug for t in self.list_technologies()}
        issues: list[tuple[str, str]] = []

        for pat in self.list_patterns():
            if pat.context not in VALID_CONTEXTS:
                issues.append((pat.id, f"Invalid context: {pat.context!r}"))
            if pat.style not in VALID_STYLES:
                issues.append((pat.id, f"Invalid style: {pat.style!r}"))
            if pat.min_tier not in TIER_ORDER:
                issues.append((pat.id, f"Invalid min_tier: {pat.min_tier!r}"))
            if not (0.0 < pat.base_weight <= 1.0):
                issues.append((pat.id, f"base_weight out of (0, 1]: {pat.base_weight}"))
            for err in validate_template(pat.template, known_slots):
                issues.append((pat.id, err))
            for tslug, boost in pat.techs:
                if tslug not in known_techs:
                    issues.append((pat.id, f"Unknown tech slug: {tslug!r}"))
                if boost <= 0:
                    issues.append((pat.id, f"Invalid tech weight_boost: {boost}"))
        return issues
