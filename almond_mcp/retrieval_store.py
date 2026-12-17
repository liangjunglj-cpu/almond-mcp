"""Persistent structured retrieval and scene state for AlmondMCP."""

from __future__ import annotations

import json
import math
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# Assets dropped from their manifest but still placed in a recorded scene.
RETIRED_LIBRARY_ID = "retired"

# Slack (mm) for validate_scene: a flush placement can land a hair outside its
# room or inside a neighbour through rotation round-off (sin 180 deg != 0), and
# the R*Tree stores float32 bounds rounded outward.
SCENE_TOLERANCE_MM = 0.5
PROPOSAL_LIFE = timedelta(hours=24)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _decode(value: str | None, default: Any) -> Any:
    if not value:
        return default
    return json.loads(value)


class AlmondStore:
    """SQLite-backed asset retrieval, spatial state, and generation plans."""

    def __init__(self, database_path: str | Path):
        self.database_path = Path(database_path).resolve()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.database_path, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS assets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    asset_id TEXT NOT NULL UNIQUE,
                    library_id TEXT NOT NULL DEFAULT 'ikea',
                    category TEXT NOT NULL,
                    series TEXT NOT NULL,
                    product TEXT NOT NULL,
                    variant TEXT NOT NULL,
                    width_mm REAL NOT NULL,
                    depth_mm REAL NOT NULL,
                    height_mm REAL NOT NULL,
                    match_status TEXT NOT NULL,
                    geometry_source_type TEXT NOT NULL,
                    file_available INTEGER NOT NULL DEFAULT 0,
                    search_text TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS asset_fts USING fts5(
                    asset_id UNINDEXED,
                    search_text,
                    tokenize = 'unicode61 remove_diacritics 2'
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS asset_rtree USING rtree(
                    asset_rowid,
                    min_x, max_x,
                    min_y, max_y,
                    min_z, max_z
                );

                CREATE TABLE IF NOT EXISTS scenes (
                    scene_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    units TEXT NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS metadata_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    inventory_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS rooms (
                    room_id TEXT PRIMARY KEY,
                    scene_id TEXT NOT NULL REFERENCES scenes(scene_id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    min_x REAL NOT NULL,
                    max_x REAL NOT NULL,
                    min_y REAL NOT NULL,
                    max_y REAL NOT NULL,
                    min_z REAL NOT NULL,
                    max_z REAL NOT NULL,
                    metadata_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS instances (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    instance_id TEXT NOT NULL UNIQUE,
                    scene_id TEXT NOT NULL REFERENCES scenes(scene_id) ON DELETE CASCADE,
                    room_id TEXT REFERENCES rooms(room_id) ON DELETE SET NULL,
                    asset_id TEXT NOT NULL REFERENCES assets(asset_id),
                    rhino_guid TEXT,
                    x_mm REAL NOT NULL,
                    y_mm REAL NOT NULL,
                    z_mm REAL NOT NULL,
                    rotation_degrees REAL NOT NULL,
                    scale REAL NOT NULL,
                    locked INTEGER NOT NULL DEFAULT 0,
                    min_x REAL NOT NULL,
                    max_x REAL NOT NULL,
                    min_y REAL NOT NULL,
                    max_y REAL NOT NULL,
                    min_z REAL NOT NULL,
                    max_z REAL NOT NULL,
                    metadata_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS instance_rtree USING rtree(
                    instance_rowid,
                    min_x, max_x,
                    min_y, max_y,
                    min_z, max_z
                );

                CREATE TABLE IF NOT EXISTS scene_revisions (
                    scene_id TEXT NOT NULL REFERENCES scenes(scene_id) ON DELETE CASCADE,
                    revision INTEGER NOT NULL,
                    operation TEXT NOT NULL,
                    patch_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (scene_id, revision)
                );

                -- Which Rhino document a scene was last read from, and the ledger edits that document
                -- does not have yet (docs/scene-sync.md). A scene made before 0.9 has no row.
                CREATE TABLE IF NOT EXISTS scene_documents (
                    scene_id TEXT PRIMARY KEY REFERENCES scenes(scene_id) ON DELETE CASCADE,
                    document_key TEXT,
                    document_name TEXT,
                    synced_at TEXT,
                    synced_revision INTEGER,
                    pending_json TEXT NOT NULL DEFAULT '{}'
                );

                -- Scene edits shown to the user and not necessarily carried out (scene_edit.py).
                CREATE TABLE IF NOT EXISTS scene_proposals (
                    proposal_id TEXT PRIMARY KEY,
                    scene_id TEXT NOT NULL REFERENCES scenes(scene_id) ON DELETE CASCADE,
                    proposal_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    committed_at TEXT
                );

                CREATE TABLE IF NOT EXISTS generation_plans (
                    plan_id TEXT PRIMARY KEY,
                    scene_id TEXT REFERENCES scenes(scene_id) ON DELETE SET NULL,
                    scope TEXT NOT NULL,
                    goal TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS generation_plan_steps (
                    plan_id TEXT NOT NULL REFERENCES generation_plans(plan_id) ON DELETE CASCADE,
                    step_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    status TEXT NOT NULL,
                    depends_on_json TEXT NOT NULL,
                    input_refs_json TEXT NOT NULL,
                    output_refs_json TEXT NOT NULL,
                    PRIMARY KEY (plan_id, step_id)
                );

                CREATE TABLE IF NOT EXISTS capsules (
                    capsule_id TEXT PRIMARY KEY,
                    capability TEXT NOT NULL,
                    definition_file TEXT NOT NULL,
                    audited INTEGER NOT NULL DEFAULT 0,
                    title TEXT NOT NULL DEFAULT '',
                    manifest_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_capsules_capability
                    ON capsules(capability, audited);

                CREATE TABLE IF NOT EXISTS validation_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ran_at TEXT NOT NULL,
                    structure_type TEXT NOT NULL,
                    material TEXT NOT NULL,
                    load_kn REAL NOT NULL,
                    member_count INTEGER NOT NULL,
                    analysis_method TEXT NOT NULL,
                    confidence TEXT NOT NULL,
                    passed INTEGER NOT NULL,
                    span_m REAL NOT NULL,
                    max_deflection_mm REAL NOT NULL,
                    deflection_limit_mm REAL NOT NULL,
                    utilization_ratio REAL NOT NULL,
                    max_stress_mpa REAL NOT NULL,
                    yield_stress_mpa REAL NOT NULL,
                    reactions_kn REAL NOT NULL,
                    verdict TEXT NOT NULL,
                    warnings_json TEXT NOT NULL,
                    guids_json TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_assets_category
                    ON assets(category, width_mm, depth_mm, height_mm);
                CREATE INDEX IF NOT EXISTS idx_instances_scene
                    ON instances(scene_id, room_id);
                CREATE INDEX IF NOT EXISTS idx_rooms_scene
                    ON rooms(scene_id);
                """
            )
            asset_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(assets)")
            }
            if "library_id" not in asset_columns:
                connection.execute(
                    "ALTER TABLE assets ADD COLUMN library_id TEXT NOT NULL DEFAULT 'ikea'"
                )
            run_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(validation_runs)")
            }
            for column, ddl in (
                ("status", "TEXT NOT NULL DEFAULT ''"),
                ("object_count", "INTEGER NOT NULL DEFAULT 0"),
                ("settings_json", "TEXT NOT NULL DEFAULT '{}'"),
            ):
                if column not in run_columns:
                    connection.execute(f"ALTER TABLE validation_runs ADD COLUMN {column} {ddl}")
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_assets_library_category
                ON assets(library_id, category, width_mm, depth_mm, height_mm)
                """
            )

    # Asset registry -----------------------------------------------------

    def sync_assets(
        self,
        assets: list[dict[str, Any]],
        library_id: str = "ikea",
    ) -> int:
        """Upsert one manifest and prune stale records only within its library."""
        library_id = library_id.strip().lower()
        if not re.fullmatch(r"[a-z0-9_-]{1,40}", library_id):
            raise ValueError("library_id must be a short lowercase identifier.")
        now = _utc_now()
        seen: list[str] = []
        with self._connect() as connection:
            for source in assets:
                asset = {
                    key: value
                    for key, value in source.items()
                    if not key.startswith("_")
                }
                asset["library_id"] = library_id
                asset_id = str(asset["asset_id"])
                dimensions = asset.get("dimensions_mm", {})
                width = float(dimensions.get("width", 0))
                depth = float(dimensions.get("depth", 0))
                height = float(dimensions.get("height", 0))
                if min(width, depth, height) <= 0:
                    raise ValueError(f"Asset {asset_id} has invalid dimensions.")

                search_text = " ".join(
                    filter(
                        None,
                        [
                            asset_id,
                            asset.get("category", ""),
                            asset.get("series", ""),
                            asset.get("product", ""),
                            asset.get("variant", ""),
                            asset.get("brand", ""),
                            asset.get("source_class", ""),
                            " ".join(asset.get("tags", [])),
                        ],
                    )
                )
                geometry_source = asset.get("geometry_source", {})
                connection.execute(
                    """
                    INSERT INTO assets (
                        asset_id, library_id, category, series, product, variant,
                        width_mm, depth_mm, height_mm, match_status,
                        geometry_source_type, file_available, search_text,
                        metadata_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(asset_id) DO UPDATE SET
                        library_id = excluded.library_id,
                        category = excluded.category,
                        series = excluded.series,
                        product = excluded.product,
                        variant = excluded.variant,
                        width_mm = excluded.width_mm,
                        depth_mm = excluded.depth_mm,
                        height_mm = excluded.height_mm,
                        match_status = excluded.match_status,
                        geometry_source_type = excluded.geometry_source_type,
                        file_available = excluded.file_available,
                        search_text = excluded.search_text,
                        metadata_json = excluded.metadata_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        asset_id,
                        library_id,
                        asset.get("category", ""),
                        asset.get("series", ""),
                        asset.get("product", ""),
                        asset.get("variant", ""),
                        width,
                        depth,
                        height,
                        asset.get("match_status", ""),
                        geometry_source.get("type", "downloaded_asset"),
                        int(bool(asset.get("file_available"))),
                        search_text,
                        _json(asset),
                        now,
                    ),
                )
                asset_row = connection.execute(
                    "SELECT id FROM assets WHERE asset_id = ?",
                    (asset_id,),
                ).fetchone()
                row_id = int(asset_row["id"])

                connection.execute(
                    "DELETE FROM asset_fts WHERE asset_id = ?",
                    (asset_id,),
                )
                connection.execute(
                    "INSERT INTO asset_fts(asset_id, search_text) VALUES (?, ?)",
                    (asset_id, search_text),
                )
                connection.execute(
                    "DELETE FROM asset_rtree WHERE asset_rowid = ?",
                    (row_id,),
                )
                spatial = asset.get("spatial", {})
                bounds = spatial.get("local_aabb", {})
                minimum = bounds.get("min", [-width / 2, -depth / 2, 0])
                maximum = bounds.get("max", [width / 2, depth / 2, height])
                connection.execute(
                    """
                    INSERT INTO asset_rtree(
                        asset_rowid, min_x, max_x, min_y, max_y, min_z, max_z
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row_id,
                        float(minimum[0]),
                        float(maximum[0]),
                        float(minimum[1]),
                        float(maximum[1]),
                        float(minimum[2]),
                        float(maximum[2]),
                    ),
                )
                seen.append(asset_id)

            if seen:
                placeholders = ",".join("?" for _ in seen)
                stale_rows = connection.execute(
                    f"""
                    SELECT id, asset_id FROM assets
                    WHERE library_id = ? AND asset_id NOT IN ({placeholders})
                    """,
                    [library_id, *seen],
                ).fetchall()
            else:
                stale_rows = connection.execute(
                    "SELECT id, asset_id FROM assets WHERE library_id = ?",
                    (library_id,),
                ).fetchall()
            for stale in stale_rows:
                connection.execute(
                    "DELETE FROM asset_fts WHERE asset_id = ?",
                    (stale["asset_id"],),
                )
                connection.execute(
                    "DELETE FROM asset_rtree WHERE asset_rowid = ?",
                    (stale["id"],),
                )
                referenced = connection.execute(
                    "SELECT 1 FROM instances WHERE asset_id = ? LIMIT 1",
                    (stale["asset_id"],),
                ).fetchone()
                if referenced:
                    # Scene history still points at this asset: keep the row
                    # for lookups but take it out of its library and search.
                    connection.execute(
                        """
                        UPDATE assets SET library_id = ?, file_available = 0,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (RETIRED_LIBRARY_ID, now, stale["id"]),
                    )
                else:
                    connection.execute(
                        "DELETE FROM assets WHERE id = ?",
                        (stale["id"],),
                    )
        return len(seen)

    @staticmethod
    def compact_asset(asset: dict[str, Any]) -> dict[str, Any]:
        return {
            "asset_id": asset["asset_id"],
            "library_id": asset.get("library_id", "ikea"),
            "brand": asset.get("brand", "IKEA"),
            "source_class": asset.get("source_class", "ikea_catalogue"),
            "catalogue_status": asset.get("catalogue_status"),
            "category": asset.get("category"),
            "series": asset.get("series"),
            "product": asset.get("product"),
            "variant": asset.get("variant"),
            "size_mm": [
                asset.get("dimensions_mm", {}).get("width"),
                asset.get("dimensions_mm", {}).get("depth"),
                asset.get("dimensions_mm", {}).get("height"),
            ],
            "match": asset.get("match_status"),
            "source_type": asset.get("geometry_source", {}).get("type"),
            "available": bool(asset.get("file_available")),
        }

    def search_assets(
        self,
        query: str = "",
        library_id: str | tuple[str, ...] = "",
        category: str = "",
        max_width_mm: float = 0,
        max_depth_mm: float = 0,
        max_height_mm: float = 0,
        exact_dimensions_only: bool = False,
        limit: int = 10,
        offset: int = 0,
    ) -> dict[str, Any]:
        limit = max(1, min(int(limit), 50))
        offset = max(0, int(offset))
        clauses: list[str] = []
        parameters: list[Any] = []
        joins = ""
        ordering = "a.series, a.product, a.asset_id"

        libraries = (library_id,) if isinstance(library_id, str) else library_id
        libraries = [name.strip().lower() for name in libraries if name.strip()]
        if libraries:
            clauses.append(f"a.library_id IN ({','.join('?' * len(libraries))})")
            parameters.extend(libraries)
        else:
            clauses.append("a.library_id != ?")
            parameters.append(RETIRED_LIBRARY_ID)
        tokens = re.findall(r"[\w-]+", query.lower(), flags=re.UNICODE)
        if tokens:
            joins = "JOIN asset_fts ON asset_fts.asset_id = a.asset_id"
            fts_query = " OR ".join(f'"{token}"*' for token in tokens[:12])
            clauses.append("asset_fts MATCH ?")
            parameters.append(fts_query)
            ordering = "bm25(asset_fts), a.series, a.product"
        if category.strip():
            clauses.append("a.category = ?")
            parameters.append(category.strip().lower())
        if max_width_mm > 0:
            clauses.append("a.width_mm <= ?")
            parameters.append(float(max_width_mm))
        if max_depth_mm > 0:
            clauses.append("a.depth_mm <= ?")
            parameters.append(float(max_depth_mm))
        if max_height_mm > 0:
            clauses.append("a.height_mm <= ?")
            parameters.append(float(max_height_mm))
        if exact_dimensions_only:
            clauses.append("a.match_status = 'exact_dimensions'")

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        count_sql = f"SELECT COUNT(*) AS count FROM assets a {joins} {where}"
        query_sql = f"""
            SELECT a.metadata_json
            FROM assets a
            {joins}
            {where}
            ORDER BY {ordering}
            LIMIT ? OFFSET ?
        """
        with self._connect() as connection:
            total = int(connection.execute(count_sql, parameters).fetchone()["count"])
            rows = connection.execute(
                query_sql,
                [*parameters, limit, offset],
            ).fetchall()
        assets = [
            self.compact_asset(_decode(row["metadata_json"], {}))
            for row in rows
        ]
        next_offset = offset + len(assets)
        return {
            "total": total,
            "offset": offset,
            "limit": limit,
            "next_offset": next_offset if next_offset < total else None,
            "assets": assets,
        }

    def get_asset(
        self,
        asset_id: str,
        library_id: str = "",
    ) -> dict[str, Any] | None:
        clauses = ["asset_id = ?"]
        parameters: list[Any] = [asset_id]
        if library_id.strip():
            clauses.append("library_id = ?")
            parameters.append(library_id.strip().lower())
        with self._connect() as connection:
            row = connection.execute(
                f"SELECT metadata_json FROM assets WHERE {' AND '.join(clauses)}",
                parameters,
            ).fetchone()
        return _decode(row["metadata_json"], {}) if row else None

    def asset_stats(self, library_id: str = "") -> dict[str, Any]:
        where = ""
        parameters: list[Any] = []
        if library_id.strip():
            where = "WHERE library_id = ?"
            parameters.append(library_id.strip().lower())
        with self._connect() as connection:
            total = int(connection.execute(
                f"SELECT COUNT(*) AS count FROM assets {where}",
                parameters,
            ).fetchone()["count"])
            categories = [
                {"category": row["category"], "count": int(row["count"])}
                for row in connection.execute(
                    f"""
                    SELECT category, COUNT(*) AS count FROM assets
                    {where}
                    GROUP BY category ORDER BY category
                    """,
                    parameters,
                )
            ]
            libraries = [
                {"library_id": row["library_id"], "count": int(row["count"])}
                for row in connection.execute(
                    """
                    SELECT library_id, COUNT(*) AS count FROM assets
                    GROUP BY library_id ORDER BY library_id
                    """
                )
            ]
        return {"total": total, "libraries": libraries, "categories": categories}

    # Capsule registry ---------------------------------------------------

    def sync_capsules(self, manifests: list[dict[str, Any]]) -> int:
        """Upsert capsule manifests and prune capsules absent from the batch."""
        now = _utc_now()
        seen: list[str] = []
        with self._connect() as connection:
            for manifest in manifests:
                if not isinstance(manifest, dict):
                    raise ValueError("Each capsule manifest must be a dict.")
                missing = [
                    key
                    for key in ("capsule_id", "capability", "definition_file",
                                "inputs", "outputs", "audited")
                    if key not in manifest
                ]
                if missing:
                    raise ValueError(
                        f"Capsule manifest is missing keys: {', '.join(missing)}"
                    )
                capsule_id = str(manifest["capsule_id"]).strip()
                if not capsule_id:
                    raise ValueError("capsule_id must be a non-empty string.")
                connection.execute(
                    """
                    INSERT INTO capsules (
                        capsule_id, capability, definition_file, audited,
                        title, manifest_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(capsule_id) DO UPDATE SET
                        capability = excluded.capability,
                        definition_file = excluded.definition_file,
                        audited = excluded.audited,
                        title = excluded.title,
                        manifest_json = excluded.manifest_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        capsule_id,
                        str(manifest["capability"]).strip().lower(),
                        str(manifest["definition_file"]).strip(),
                        int(bool(manifest["audited"])),
                        str(manifest.get("title", "")).strip(),
                        _json(manifest),
                        now,
                    ),
                )
                seen.append(capsule_id)

            if seen:
                placeholders = ",".join("?" for _ in seen)
                connection.execute(
                    f"DELETE FROM capsules WHERE capsule_id NOT IN ({placeholders})",
                    seen,
                )
            else:
                connection.execute("DELETE FROM capsules")
        return len(seen)

    @staticmethod
    def compact_capsule(manifest: dict[str, Any]) -> dict[str, Any]:
        return {
            "capsule_id": manifest.get("capsule_id"),
            "capability": manifest.get("capability"),
            "structure_type": manifest.get("structure_type"),
            "definition_file": manifest.get("definition_file"),
            "title": manifest.get("title", ""),
            "audited": bool(manifest.get("audited")),
            "inputs": [port.get("name") for port in manifest.get("inputs", [])],
            "outputs": [port.get("name") for port in manifest.get("outputs", [])],
        }

    def search_capsules(
        self,
        query: str = "",
        capability: str = "",
        audited_only: bool = False,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        limit = max(1, min(int(limit), 50))
        offset = max(0, int(offset))
        clauses: list[str] = []
        parameters: list[Any] = []

        if capability.strip():
            clauses.append("capability = ?")
            parameters.append(capability.strip().lower())
        if audited_only:
            clauses.append("audited = 1")
        tokens = re.findall(r"[\w-]+", query.lower(), flags=re.UNICODE)
        for token in tokens[:12]:
            clauses.append(
                "(LOWER(capsule_id) LIKE ? OR LOWER(title) LIKE ? "
                "OR LOWER(definition_file) LIKE ? OR LOWER(manifest_json) LIKE ?)"
            )
            pattern = f"%{token}%"
            parameters.extend([pattern, pattern, pattern, pattern])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as connection:
            total = int(connection.execute(
                f"SELECT COUNT(*) AS count FROM capsules {where}",
                parameters,
            ).fetchone()["count"])
            rows = connection.execute(
                f"""
                SELECT manifest_json FROM capsules
                {where}
                ORDER BY audited DESC, capsule_id
                LIMIT ? OFFSET ?
                """,
                [*parameters, limit, offset],
            ).fetchall()
        capsules = [
            self.compact_capsule(_decode(row["manifest_json"], {}))
            for row in rows
        ]
        next_offset = offset + len(capsules)
        return {
            "total": total,
            "offset": offset,
            "limit": limit,
            "next_offset": next_offset if next_offset < total else None,
            "capsules": capsules,
        }

    def get_capsule(self, capsule_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT manifest_json FROM capsules WHERE capsule_id = ?",
                (capsule_id.strip(),),
            ).fetchone()
        return _decode(row["manifest_json"], {}) if row else None

    # Scene ledger -------------------------------------------------------

    def create_scene(self, name: str, units: str = "mm") -> dict[str, Any]:
        units = units.lower().strip()
        if units not in {"mm", "cm", "m", "in", "ft"}:
            raise ValueError("units must be mm, cm, m, in, or ft.")
        scene_id = f"scene_{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO scenes(scene_id, name, units, revision, created_at, updated_at)
                VALUES (?, ?, ?, 0, ?, ?)
                """,
                (scene_id, name.strip() or "Untitled scene", units, now, now),
            )
            connection.execute("INSERT INTO scene_documents(scene_id) VALUES (?)", (scene_id,))
        return self.get_scene(scene_id)

    def get_scene(self, scene_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            scene = connection.execute(
                "SELECT * FROM scenes WHERE scene_id = ?",
                (scene_id,),
            ).fetchone()
            if not scene:
                return None
            room_count = int(connection.execute(
                "SELECT COUNT(*) AS count FROM rooms WHERE scene_id = ?",
                (scene_id,),
            ).fetchone()["count"])
            instance_count = int(connection.execute(
                "SELECT COUNT(*) AS count FROM instances WHERE scene_id = ?",
                (scene_id,),
            ).fetchone()["count"])
            source = connection.execute(
                "SELECT document_name, synced_at FROM scene_documents WHERE scene_id = ?",
                (scene_id,),
            ).fetchone()
        return {
            "scene_id": scene["scene_id"],
            "name": scene["name"],
            "units": scene["units"],
            "revision": int(scene["revision"]),
            "rooms": room_count,
            "instances": instance_count,
            "updated_at": scene["updated_at"],
            "document": source["document_name"] if source else None,
            "synced_at": source["synced_at"] if source else None,
        }

    def upsert_room(
        self,
        scene_id: str,
        name: str,
        bounds_mm: list[float],
        room_id: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if len(bounds_mm) != 6:
            raise ValueError("bounds_mm must be [min_x, min_y, min_z, max_x, max_y, max_z].")
        values = [float(value) for value in bounds_mm]
        if not all(math.isfinite(value) for value in values):
            raise ValueError("Room bounds must be finite.")
        min_x, min_y, min_z, max_x, max_y, max_z = values
        if min_x >= max_x or min_y >= max_y or min_z >= max_z:
            raise ValueError("Room bounds must have positive volume.")
        if not self.get_scene(scene_id):
            raise KeyError(f"Unknown scene_id: {scene_id}")
        room_id = room_id.strip()
        if not room_id:
            # True upsert semantics: an omitted room_id matches an existing
            # room of the same name instead of minting a duplicate.
            with self._connect() as connection:
                existing = connection.execute(
                    "SELECT room_id FROM rooms WHERE scene_id = ? AND name = ?",
                    (scene_id, name.strip() or ""),
                ).fetchone()
            room_id = existing["room_id"] if existing else f"room_{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        patch = {
            "room_id": room_id,
            "name": name,
            "bounds_mm": values,
        }
        with self._connect() as connection:
            owner = connection.execute("SELECT scene_id FROM rooms WHERE room_id = ?", (room_id,)).fetchone()
            if owner and owner["scene_id"] != scene_id:
                raise KeyError("room_id belongs to another scene.")
            connection.execute(
                """
                INSERT INTO rooms(
                    room_id, scene_id, name,
                    min_x, max_x, min_y, max_y, min_z, max_z,
                    metadata_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(room_id) DO UPDATE SET
                    name = excluded.name,
                    min_x = excluded.min_x,
                    max_x = excluded.max_x,
                    min_y = excluded.min_y,
                    max_y = excluded.max_y,
                    min_z = excluded.min_z,
                    max_z = excluded.max_z,
                    metadata_json = excluded.metadata_json,
                    updated_at = excluded.updated_at
                """,
                (
                    room_id, scene_id, name.strip() or room_id,
                    min_x, max_x, min_y, max_y, min_z, max_z,
                    _json(metadata or {}), now, now,
                ),
            )
            revision = self._record_revision(
                connection, scene_id, "upsert_room", patch
            )
            self._mark_pending(connection, scene_id, "rooms", room_id)
        return {"room_id": room_id, "scene_id": scene_id, "revision": revision}

    def upsert_instance(
        self,
        scene_id: str,
        asset_id: str,
        x_mm: float,
        y_mm: float,
        z_mm: float | None = None,
        rotation_degrees: float = 0,
        scale: float = 1,
        room_id: str = "",
        instance_id: str = "",
        locked: bool = False,
        rhino_guid: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not self.get_scene(scene_id):
            raise KeyError(f"Unknown scene_id: {scene_id}")
        asset = self.get_asset(asset_id)
        if not asset:
            raise KeyError(f"Unknown asset_id: {asset_id}")
        room_floor_z = 0.0
        if room_id:
            with self._connect() as connection:
                room = connection.execute(
                    "SELECT scene_id, min_z FROM rooms WHERE room_id = ?",
                    (room_id,),
                ).fetchone()
            if not room or room["scene_id"] != scene_id:
                raise KeyError("room_id does not belong to the scene.")
            room_floor_z = float(room["min_z"])
        # An omitted z means "standing on the floor of its room" - rooms may
        # sit at storey elevation (e.g. an office floor at z=18000).
        if z_mm is None:
            z_mm = room_floor_z
        numeric = [x_mm, y_mm, z_mm, rotation_degrees, scale]
        if not all(math.isfinite(float(value)) for value in numeric):
            raise ValueError("Instance transform values must be finite.")
        if scale <= 0:
            raise ValueError("scale must be greater than zero.")

        from .scene_document import as_guid
        rhino_guid = as_guid(rhino_guid) or rhino_guid
        instance_id = instance_id.strip() or f"instance_{uuid.uuid4().hex[:12]}"
        bounds = self._world_aabb(
            asset,
            float(x_mm),
            float(y_mm),
            float(z_mm),
            float(rotation_degrees),
            float(scale),
        )
        now = _utc_now()
        patch = {
            "instance_id": instance_id,
            "asset_id": asset_id,
            "room_id": room_id or None,
            "transform": [x_mm, y_mm, z_mm, rotation_degrees, scale],
            "locked": bool(locked),
        }
        with self._connect() as connection:
            before = connection.execute(
                "SELECT scene_id, metadata_json FROM instances WHERE instance_id = ?", (instance_id,)
            ).fetchone()
            if before and before["scene_id"] != scene_id:
                raise KeyError("instance_id belongs to another scene.")
            if before and metadata is None:
                # A new pose outdates what was read from Rhino; only the link to the objects still holds.
                metadata = _decode(before["metadata_json"], {})
                if "document" in metadata:
                    metadata["document"] = {"guids": metadata["document"].get("guids", [])}
                    if rhino_guid and rhino_guid not in metadata["document"]["guids"]:
                        metadata.pop("document")
            connection.execute(
                """
                INSERT INTO instances(
                    instance_id, scene_id, room_id, asset_id, rhino_guid,
                    x_mm, y_mm, z_mm, rotation_degrees, scale, locked,
                    min_x, max_x, min_y, max_y, min_z, max_z,
                    metadata_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(instance_id) DO UPDATE SET
                    room_id = excluded.room_id,
                    asset_id = excluded.asset_id,
                    rhino_guid = COALESCE(excluded.rhino_guid, instances.rhino_guid),
                    x_mm = excluded.x_mm,
                    y_mm = excluded.y_mm,
                    z_mm = excluded.z_mm,
                    rotation_degrees = excluded.rotation_degrees,
                    scale = excluded.scale,
                    locked = excluded.locked,
                    min_x = excluded.min_x,
                    max_x = excluded.max_x,
                    min_y = excluded.min_y,
                    max_y = excluded.max_y,
                    min_z = excluded.min_z,
                    max_z = excluded.max_z,
                    metadata_json = excluded.metadata_json,
                    updated_at = excluded.updated_at
                """,
                (
                    instance_id, scene_id, room_id or None, asset_id,
                    rhino_guid or None,
                    float(x_mm), float(y_mm), float(z_mm),
                    float(rotation_degrees), float(scale), int(bool(locked)),
                    *bounds, _json(metadata or {}), now, now,
                ),
            )
            row = connection.execute(
                "SELECT id FROM instances WHERE instance_id = ?",
                (instance_id,),
            ).fetchone()
            connection.execute(
                "DELETE FROM instance_rtree WHERE instance_rowid = ?",
                (row["id"],),
            )
            connection.execute(
                """
                INSERT INTO instance_rtree(
                    instance_rowid, min_x, max_x, min_y, max_y, min_z, max_z
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (row["id"], *bounds),
            )
            revision = self._record_revision(
                connection, scene_id, "upsert_instance", patch
            )
            self._mark_pending(connection, scene_id, "instances", instance_id)
        return {
            "instance_id": instance_id,
            "scene_id": scene_id,
            "asset_id": asset_id,
            "world_aabb_mm": {
                "min": [bounds[0], bounds[2], bounds[4]],
                "max": [bounds[1], bounds[3], bounds[5]],
            },
            "revision": revision,
        }

    @staticmethod
    def _world_aabb(
        asset: dict[str, Any],
        x: float,
        y: float,
        z: float,
        rotation_degrees: float,
        scale: float,
    ) -> tuple[float, float, float, float, float, float]:
        dimensions = asset.get("dimensions_mm", {})
        width = float(dimensions.get("width", 0))
        depth = float(dimensions.get("depth", 0))
        height = float(dimensions.get("height", 0))
        bounds = asset.get("spatial", {}).get("local_aabb", {})
        minimum = bounds.get("min", [-width / 2, -depth / 2, 0])
        maximum = bounds.get("max", [width / 2, depth / 2, height])
        angle = math.radians(rotation_degrees)
        cosine = math.cos(angle)
        sine = math.sin(angle)
        world_xy = []
        for local_x in (float(minimum[0]), float(maximum[0])):
            for local_y in (float(minimum[1]), float(maximum[1])):
                scaled_x = local_x * scale
                scaled_y = local_y * scale
                world_xy.append((
                    x + scaled_x * cosine - scaled_y * sine,
                    y + scaled_x * sine + scaled_y * cosine,
                ))
        return (
            min(point[0] for point in world_xy),
            max(point[0] for point in world_xy),
            min(point[1] for point in world_xy),
            max(point[1] for point in world_xy),
            z + float(minimum[2]) * scale,
            z + float(maximum[2]) * scale,
        )

    # Structural validation history ---------------------------------------

    def record_validation_run(
        self,
        request: dict[str, Any],
        result: dict[str, Any],
        guids: list[str],
        settings: dict[str, Any] | None = None,
    ) -> int:
        """Persists one validate_structure run for later report export.

        member_count counts the structural members the analysis reported
        (support points and other non-member objects excluded); object_count
        is every GUID passed in. settings holds the run options that change
        the result (floor loads, design code, connections, stability...)."""
        results = result.get("results") or {}
        members = {
            g
            for entry in results.get("per_element_utilization") or []
            if isinstance(entry, dict)
            for g in entry.get("source_guids") or []
        }
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO validation_runs(
                    ran_at, structure_type, material, load_kn, member_count,
                    analysis_method, confidence, passed, span_m,
                    max_deflection_mm, deflection_limit_mm, utilization_ratio,
                    max_stress_mpa, yield_stress_mpa, reactions_kn,
                    verdict, warnings_json, guids_json,
                    status, object_count, settings_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _utc_now(),
                    str(request.get("structure_type", "beam")),
                    str(request.get("material", "Steel")),
                    float(request.get("load_kn", 10.0)),
                    len(members) if members else len(guids),
                    str(results.get("analysis_method", "unknown")),
                    str(result.get("confidence", "unknown")),
                    1 if result.get("passed") else 0,
                    float(results.get("span_m", 0.0) or 0.0),
                    float(results.get("max_deflection_mm", 0.0) or 0.0),
                    float(results.get("deflection_limit_mm", 0.0) or 0.0),
                    float(results.get("utilization_ratio", 0.0) or 0.0),
                    float(results.get("max_stress_mpa", 0.0) or 0.0),
                    float(results.get("yield_stress_mpa", 0.0) or 0.0),
                    float(results.get("reactions_kn", 0.0) or 0.0),
                    str(result.get("verdict", "")),
                    _json(result.get("warnings") or []),
                    _json(list(guids)),
                    str(result.get("status", "")),
                    len(guids),
                    _json(settings or {}),
                ),
            )
            return int(cursor.lastrowid)

    def list_validation_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM validation_runs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        runs = []
        for row in rows:
            run = {key: row[key] for key in row.keys()}
            run["status"] = run["status"] or ("pass" if run["passed"] else "fail")
            run["passed"] = None if run["status"] == "indicative" else bool(run["passed"])
            run["object_count"] = run["object_count"] or len(json.loads(run["guids_json"] or "[]"))
            run["settings"] = json.loads(run.pop("settings_json") or "{}")
            run["warnings"] = json.loads(run.pop("warnings_json") or "[]")
            run["guids"] = json.loads(run.pop("guids_json") or "[]")
            runs.append(run)
        return runs

    def remove_instance(self, scene_id: str, instance_id: str) -> dict[str, Any]:
        if not self.get_scene(scene_id):
            raise KeyError(f"Unknown scene_id: {scene_id}")
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM instances WHERE scene_id = ? AND instance_id = ?",
                (scene_id, instance_id),
            ).fetchone()
            if not row:
                raise KeyError(f"Unknown instance_id: {instance_id}")
            before = self._instance_record(row)
            self._delete_instance(connection, row["id"])
            revision = self._record_revision(
                connection, scene_id, "remove_instance", {"instance_id": instance_id, "before": before}
            )
            self._mark_pending(connection, scene_id, "instances", instance_id, before["guids"])
        return {"instance_id": instance_id, "scene_id": scene_id, "revision": revision,
                "rhino_guids": before["guids"]}

    def remove_room(self, scene_id: str, room_id: str) -> dict[str, Any]:
        """Deletes a room; its instances stay in the scene, orphaned."""
        if not self.get_scene(scene_id):
            raise KeyError(f"Unknown scene_id: {scene_id}")
        with self._connect() as connection:
            orphaned = connection.execute(
                "UPDATE instances SET room_id = NULL WHERE scene_id = ? AND room_id = ?",
                (scene_id, room_id),
            ).rowcount
            cursor = connection.execute(
                "DELETE FROM rooms WHERE scene_id = ? AND room_id = ?",
                (scene_id, room_id),
            )
            if cursor.rowcount == 0:
                raise KeyError(f"Unknown room_id: {room_id}")
            revision = self._record_revision(
                connection, scene_id, "remove_room",
                {"room_id": room_id, "orphaned_instances": orphaned},
            )
            self._mark_pending(connection, scene_id, "rooms", room_id)
        return {
            "room_id": room_id,
            "scene_id": scene_id,
            "orphaned_instances": orphaned,
            "revision": revision,
        }

    def capture_metadata_snapshot(self, name: str, inventory: dict[str, Any]) -> dict[str, Any]:
        """Append an immutable local baseline; never alter Rhino or an existing snapshot."""
        from .scene_audit import validate_inventory
        validate_inventory(inventory)
        if inventory['missing_ids']:
            raise ValueError('Cannot capture a baseline with missing Rhino objects')
        if not isinstance(name, str) or not name.strip() or len(name) > 200:
            raise ValueError('Snapshot name must contain 1 to 200 characters')
        snapshot_id = 'metadata-' + uuid.uuid4().hex
        created_at = _utc_now()
        encoded = json.dumps(inventory, ensure_ascii=False, allow_nan=False)
        with self._connect() as connection:
            connection.execute(
                'INSERT INTO metadata_snapshots(snapshot_id,name,inventory_json,created_at) VALUES(?,?,?,?)',
                (snapshot_id, name.strip(), encoded, created_at),
            )
        return {'snapshot_id':snapshot_id,'name':name.strip(),'created_at':created_at,
                'object_count':len(inventory['objects']),'document_key':inventory['document_key']}

    def get_metadata_snapshot(self, snapshot_id: str) -> dict[str, Any] | None:
        """Return a detached baseline. Audit callers cannot update the persisted record."""
        with self._connect() as connection:
            row = connection.execute('SELECT * FROM metadata_snapshots WHERE snapshot_id=?',(snapshot_id,)).fetchone()
        if row is None:
            return None
        return {'snapshot_id':row['snapshot_id'],'name':row['name'],'created_at':row['created_at'],
                'inventory':json.loads(row['inventory_json'])}

    def scene_instances(self, scene_id: str) -> list[dict[str, Any]]:
        """Every instance of a scene with its world bounding box (mm), for structural loads."""
        with self._connect() as conn:
            if not conn.execute("SELECT 1 FROM scenes WHERE scene_id = ?", (scene_id,)).fetchone():
                raise KeyError(f"Unknown scene_id: {scene_id}")
            rows = conn.execute(
                """
                SELECT instance_id, asset_id, rhino_guid, scale, min_x, max_x, min_y, max_y, min_z, max_z
                FROM instances WHERE scene_id = ? ORDER BY instance_id
                """,
                (scene_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def validate_scene(self, scene_id: str, limit: int | None = 100,
                       plan: dict[str, Any] | None = None) -> dict[str, Any]:
        """Collisions and room containment. With a ``plan`` (scene_document.plan_sync) the layout is checked as
        if that plan were applied; nothing is saved. ``limit=None`` returns every finding."""
        if not self.get_scene(scene_id):
            raise KeyError(f"Unknown scene_id: {scene_id}")
        limit = -1 if limit is None else max(1, min(int(limit), 500))       # SQLite: -1 is no limit
        with self._connect() as connection:
            if plan:
                self._apply_plan(connection, plan)
            collision_rows = connection.execute(
                """
                SELECT
                    ia.instance_id AS a,
                    ib.instance_id AS b,
                    ia.asset_id AS asset_a,
                    ib.asset_id AS asset_b
                FROM instance_rtree ra
                JOIN instance_rtree rb ON ra.instance_rowid < rb.instance_rowid
                    AND ra.min_x < rb.max_x - :tol AND ra.max_x > rb.min_x + :tol
                    AND ra.min_y < rb.max_y - :tol AND ra.max_y > rb.min_y + :tol
                    AND ra.min_z < rb.max_z - :tol AND ra.max_z > rb.min_z + :tol
                JOIN instances ia ON ia.id = ra.instance_rowid
                JOIN instances ib ON ib.id = rb.instance_rowid
                WHERE ia.scene_id = :scene AND ib.scene_id = :scene
                ORDER BY ia.instance_id, ib.instance_id
                LIMIT :limit
                """,
                {"scene": scene_id, "limit": limit, "tol": SCENE_TOLERANCE_MM},
            ).fetchall()
            outside_rows = connection.execute(
                """
                SELECT i.instance_id, i.room_id,
                    i.min_x, i.min_y, i.min_z, i.max_x, i.max_y, i.max_z,
                    i.min_x < r.min_x - :tol OR i.max_x > r.max_x + :tol AS out_x,
                    i.min_y < r.min_y - :tol OR i.max_y > r.max_y + :tol AS out_y,
                    i.min_z < r.min_z - :tol OR i.max_z > r.max_z + :tol AS out_z
                FROM instances i
                JOIN rooms r ON r.room_id = i.room_id
                WHERE i.scene_id = :scene
                  AND (
                    i.min_x < r.min_x - :tol OR i.max_x > r.max_x + :tol OR
                    i.min_y < r.min_y - :tol OR i.max_y > r.max_y + :tol OR
                    i.min_z < r.min_z - :tol OR i.max_z > r.max_z + :tol
                  )
                ORDER BY i.instance_id
                LIMIT :limit
                """,
                {"scene": scene_id, "limit": limit, "tol": SCENE_TOLERANCE_MM},
            ).fetchall()
            rooms = {row["room_id"]: {"bounds_mm": [row[k] for k in ("min_x", "min_y", "min_z", "max_x", "max_y", "max_z")]}
                     for row in connection.execute("SELECT * FROM rooms WHERE scene_id = ?", (scene_id,))}
            if plan:
                connection.rollback()
        collisions = [
            {
                "instances": [row["a"], row["b"]],
                "assets": [row["asset_a"], row["asset_b"]],
                "kind": "physical_aabb",
            }
            for row in collision_rows
        ]
        from .scene_document import room_at
        outside = []
        for row in outside_rows:
            item = {
                "instance_id": row["instance_id"],
                "room_id": row["room_id"],
                "failing_axes": [
                    axis for axis, flag in
                    (("x", row["out_x"]), ("y", row["out_y"]), ("z", row["out_z"]))
                    if flag
                ],
            }
            stands_in = room_at(rooms, [row[k] for k in ("min_x", "min_y", "min_z", "max_x", "max_y", "max_z")])
            if stands_in and stands_in != row["room_id"]:
                item["stands_in_room"] = stands_in
            outside.append(item)
        return {
            "scene_id": scene_id,
            "passed": not collisions and not outside,
            "collision_count": len(collisions),
            "outside_room_count": len(outside),
            "collisions": collisions,
            "outside_room": outside,
            "method": "rtree_world_aabb_broad_phase",
            "tolerance_mm": SCENE_TOLERANCE_MM,
        }

    # The scene as the Rhino document holds it (scene_document.py) -------

    @staticmethod
    def _delete_instance(connection: sqlite3.Connection, row_id: int) -> None:
        connection.execute("DELETE FROM instance_rtree WHERE instance_rowid = ?", (row_id,))
        connection.execute("DELETE FROM instances WHERE id = ?", (row_id,))

    @staticmethod
    def _instance_record(row: sqlite3.Row) -> dict[str, Any]:
        metadata = _decode(row["metadata_json"], {})
        from .scene_document import as_guid
        guid = as_guid(row["rhino_guid"]) or None
        guids = (metadata.get("document") or {}).get("guids") or []
        return {
            "instance_id": row["instance_id"], "asset_id": row["asset_id"], "room_id": row["room_id"],
            "rhino_guid": guid, "guids": guids if guid in guids else [guid] if guid else [],
            "pose": {"x_mm": row["x_mm"], "y_mm": row["y_mm"], "z_mm": row["z_mm"],
                     "rotation_degrees": row["rotation_degrees"], "scale": row["scale"]},
            "locked": bool(row["locked"]), "metadata": metadata,
            "bounds_mm": [row[k] for k in ("min_x", "min_y", "min_z", "max_x", "max_y", "max_z")],
        }

    @staticmethod
    def _pending(connection: sqlite3.Connection, scene_id: str) -> dict[str, Any]:
        row = connection.execute("SELECT pending_json FROM scene_documents WHERE scene_id = ?", (scene_id,)).fetchone()
        pending = _decode(row["pending_json"], {}) if row else {}
        return {"rooms": pending.get("rooms", {}), "instances": pending.get("instances", {})}

    def _mark_pending(self, connection: sqlite3.Connection, scene_id: str, kind: str, item_id: str,
                      guids: list[str] | None = None) -> None:
        """Note a ledger edit the Rhino document does not have yet; on the next sync it wins over the document.
        A scene without a scene_documents row predates the table: all of it is such an edit, so no row is made."""
        pending = self._pending(connection, scene_id)
        pending[kind][item_id] = guids or []
        connection.execute("UPDATE scene_documents SET pending_json = ? WHERE scene_id = ?", (_json(pending), scene_id))

    def scene_state(self, scene_id: str) -> dict[str, Any] | None:
        """The whole ledger of one scene, as scene_document.plan_sync compares it with the document."""
        with self._connect() as connection:
            scene = connection.execute("SELECT * FROM scenes WHERE scene_id = ?", (scene_id,)).fetchone()
            rooms = connection.execute("SELECT * FROM rooms WHERE scene_id = ? ORDER BY room_id", (scene_id,)).fetchall()
            instances = connection.execute(
                "SELECT * FROM instances WHERE scene_id = ? ORDER BY instance_id", (scene_id,)).fetchall()
            others = connection.execute("SELECT * FROM instances WHERE scene_id != ?", (scene_id,)).fetchall()
            other_rooms = connection.execute("SELECT room_id FROM rooms WHERE scene_id != ?", (scene_id,)).fetchall()
            source = connection.execute("SELECT * FROM scene_documents WHERE scene_id = ?", (scene_id,)).fetchone()
            pending = self._pending(connection, scene_id)
        foreign = [self._instance_record(row) for row in others]
        return {
            "scene_id": scene_id,
            "exists": scene is not None,
            "name": scene["name"] if scene else None,
            "units": scene["units"] if scene else None,
            "revision": int(scene["revision"]) if scene else 0,
            "rooms": {row["room_id"]: {
                "room_id": row["room_id"], "name": row["name"], "metadata": _decode(row["metadata_json"], {}),
                "bounds_mm": [row[k] for k in ("min_x", "min_y", "min_z", "max_x", "max_y", "max_z")],
            } for row in rooms},
            "instances": {row["instance_id"]: self._instance_record(row) for row in instances},
            "other_instance_ids": {row["instance_id"] for row in foreign},
            "other_guids": {guid for row in foreign for guid in row["guids"]},
            "other_room_ids": {row["room_id"] for row in other_rooms},
            # "before 0.9": a scene whose placements were never tagged with their ledger row
            "legacy": scene is not None and source is None,
            "document_key": source["document_key"] if source else None,
            "document_name": source["document_name"] if source else None,
            "synced_at": source["synced_at"] if source else None,
            "pending": pending,
        }

    def _apply_plan(self, connection: sqlite3.Connection, plan: dict[str, Any]) -> int | None:
        """Make the ledger match a scene_document.plan_sync plan; the new revision, or None if nothing differed."""
        scene_id, now = plan["scene_id"], _utc_now()
        if plan.get("create_scene"):
            connection.execute(
                "INSERT INTO scenes(scene_id, name, units, revision, created_at, updated_at) VALUES (?, ?, ?, 0, ?, ?)",
                (scene_id, plan["create_scene"]["name"], plan["create_scene"]["units"], now, now),
            )
        for room in plan["rooms"]:
            low, high = room["bounds_mm"][:3], room["bounds_mm"][3:]
            connection.execute(
                """
                INSERT INTO rooms(room_id, scene_id, name, min_x, max_x, min_y, max_y, min_z, max_z,
                                  metadata_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(room_id) DO UPDATE SET name = excluded.name,
                    min_x = excluded.min_x, max_x = excluded.max_x, min_y = excluded.min_y, max_y = excluded.max_y,
                    min_z = excluded.min_z, max_z = excluded.max_z,
                    metadata_json = excluded.metadata_json, updated_at = excluded.updated_at
                """,
                (room["room_id"], scene_id, room["name"], low[0], high[0], low[1], high[1], low[2], high[2],
                 _json(room["metadata"]), now, now),
            )
        for instance_id in plan["remove_instances"]:
            row = connection.execute("SELECT id FROM instances WHERE scene_id = ? AND instance_id = ?",
                                     (scene_id, instance_id)).fetchone()
            if row:
                self._delete_instance(connection, row["id"])
        for item in plan["instances"]:
            pose, b = item["pose"], item["bounds_mm"]
            bounds = (b[0], b[3], b[1], b[4], b[2], b[5])
            connection.execute(
                """
                INSERT INTO instances(instance_id, scene_id, room_id, asset_id, rhino_guid,
                    x_mm, y_mm, z_mm, rotation_degrees, scale, locked,
                    min_x, max_x, min_y, max_y, min_z, max_z, metadata_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(instance_id) DO UPDATE SET
                    room_id = excluded.room_id, asset_id = excluded.asset_id, rhino_guid = excluded.rhino_guid,
                    x_mm = excluded.x_mm, y_mm = excluded.y_mm, z_mm = excluded.z_mm,
                    rotation_degrees = excluded.rotation_degrees, scale = excluded.scale, locked = excluded.locked,
                    min_x = excluded.min_x, max_x = excluded.max_x, min_y = excluded.min_y, max_y = excluded.max_y,
                    min_z = excluded.min_z, max_z = excluded.max_z,
                    metadata_json = excluded.metadata_json, updated_at = excluded.updated_at
                """,
                (item["instance_id"], scene_id, item["room_id"], item["asset_id"], item["rhino_guid"],
                 pose["x_mm"], pose["y_mm"], pose["z_mm"], pose["rotation_degrees"], pose["scale"],
                 int(item["locked"]), *bounds, _json(item["metadata"]), now, now),
            )
            row = connection.execute("SELECT id FROM instances WHERE instance_id = ?", (item["instance_id"],)).fetchone()
            connection.execute("DELETE FROM instance_rtree WHERE instance_rowid = ?", (row["id"],))
            connection.execute(
                "INSERT INTO instance_rtree(instance_rowid, min_x, max_x, min_y, max_y, min_z, max_z) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)", (row["id"], *bounds))
        for room_id in plan["remove_rooms"]:
            connection.execute("DELETE FROM rooms WHERE scene_id = ? AND room_id = ?", (scene_id, room_id))
        if not plan["differences"]:
            return None
        origin = plan.get("origin", {})                     # the scene edit this plan comes from, if any
        return self._record_revision(connection, scene_id, "edit_scene" if origin else "sync_document", {
            **origin, "document": plan["document"], "differences": plan["differences"], "before": plan["before"]})

    def apply_document_plan(self, plan: dict[str, Any]) -> int:
        """Save a plan: ledger rows, one revision holding every changed row as it was, and the document it came from.
        Returns the scene's revision. Pending edits stay until document_saved() says the document has them."""
        with self._connect() as connection:
            row = connection.execute("SELECT revision FROM scenes WHERE scene_id = ?", (plan["scene_id"],)).fetchone()
            if (int(row["revision"]) if row else 0) != plan["ledger_revision"]:
                raise ValueError("The ledger changed while the document was being read; run sync_scene again.")
            revision = self._apply_plan(connection, plan)
            if revision is None:
                revision = plan["ledger_revision"]
            connection.execute(
                """
                INSERT INTO scene_documents(scene_id, document_key, document_name, synced_at, synced_revision, pending_json)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(scene_id) DO UPDATE SET document_key = excluded.document_key,
                    document_name = excluded.document_name, synced_at = excluded.synced_at,
                    synced_revision = excluded.synced_revision, pending_json = excluded.pending_json
                """,
                (plan["scene_id"], plan["document"]["key"], plan["document"]["name"], _utc_now(), revision,
                 _json(plan["pending"])),
            )
        return revision

    # Proposed scene edits (scene_edit.py): in the database, so that another process can commit them, such as
    # the server after a restart or the next almond-mcp command line call.

    def save_proposal(self, scene_id: str, proposal: dict[str, Any]) -> tuple[str, str]:
        """Keep a proposal; its id and when it expires. Expired ones are deleted here."""
        proposal_id, now = f"edit_{uuid.uuid4().hex[:12]}", datetime.now(timezone.utc)
        with self._connect() as connection:
            connection.execute("DELETE FROM scene_proposals WHERE created_at < ?", ((now - PROPOSAL_LIFE).isoformat(),))
            connection.execute("INSERT INTO scene_proposals(proposal_id, scene_id, proposal_json, created_at) VALUES (?, ?, ?, ?)",
                               (proposal_id, scene_id, _json(proposal), now.isoformat()))
        return proposal_id, (now + PROPOSAL_LIFE).isoformat(timespec="minutes")

    def get_proposal(self, proposal_id: str) -> dict[str, Any] | None:
        """The proposal with its scene_id and committed_at; None when there is none or it has expired."""
        oldest = (datetime.now(timezone.utc) - PROPOSAL_LIFE).isoformat()
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM scene_proposals WHERE proposal_id = ? AND created_at >= ?",
                                     (proposal_id, oldest)).fetchone()
        return {**_decode(row["proposal_json"], {}), "scene_id": row["scene_id"], "committed_at": row["committed_at"]} if row else None

    def proposal_committed(self, proposal_id: str) -> None:
        with self._connect() as connection:
            connection.execute("UPDATE scene_proposals SET committed_at = ? WHERE proposal_id = ?", (_utc_now(), proposal_id))

    def find_scenes(self, document_key: str, guids: list[str]) -> set[str]:
        """Scenes last read from this document, or linked to one of these Rhino objects."""
        from .scene_document import as_guid
        wanted = set(guids)
        with self._connect() as connection:
            found = {row["scene_id"] for row in connection.execute(
                "SELECT scene_id FROM scene_documents WHERE document_key = ?", (document_key,))}
            found.update(row["scene_id"] for row in connection.execute(
                "SELECT scene_id, rhino_guid FROM instances WHERE rhino_guid IS NOT NULL") if as_guid(row["rhino_guid"]) in wanted)
        return found

    def document_saved(self, scene_id: str, document_key: str, document_name: str,
                       rooms: list[str], instances: list[str]) -> None:
        """The document now holds these ledger edits."""
        with self._connect() as connection:
            pending = self._pending(connection, scene_id)
            for kind, ids in (("rooms", rooms), ("instances", instances)):
                for item_id in ids:
                    pending[kind].pop(item_id, None)
            connection.execute(
                "UPDATE scene_documents SET document_key = ?, document_name = ?, pending_json = ? WHERE scene_id = ?",
                (document_key, document_name, _json(pending), scene_id),
            )

    def _record_revision(
        self,
        connection: sqlite3.Connection,
        scene_id: str,
        operation: str,
        patch: dict[str, Any],
    ) -> int:
        row = connection.execute(
            "SELECT revision FROM scenes WHERE scene_id = ?",
            (scene_id,),
        ).fetchone()
        if not row:
            raise KeyError(f"Unknown scene_id: {scene_id}")
        revision = int(row["revision"]) + 1
        now = _utc_now()
        connection.execute(
            "UPDATE scenes SET revision = ?, updated_at = ? WHERE scene_id = ?",
            (revision, now, scene_id),
        )
        connection.execute(
            """
            INSERT INTO scene_revisions(scene_id, revision, operation, patch_json, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (scene_id, revision, operation, _json(patch), now),
        )
        return revision

    # Dependency-aware generation plans --------------------------------

    def create_generation_plan(
        self,
        goal: str,
        scope: str = "house",
        scene_id: str = "",
    ) -> dict[str, Any]:
        scope = scope.lower().strip()
        if scope not in {"house", "interior", "structure", "drawing"}:
            raise ValueError("scope must be house, interior, structure, or drawing.")
        if scene_id and not self.get_scene(scene_id):
            raise KeyError(f"Unknown scene_id: {scene_id}")
        templates = {
            "house": [
                ("programme", "reason", []),
                ("retrieve_structural_logic", "retrieve", ["programme"]),
                ("generate_structure", "execute", ["retrieve_structural_logic"]),
                ("validate_structure", "validate", ["generate_structure"]),
                ("define_rooms", "execute", ["validate_structure"]),
                ("retrieve_assets", "retrieve", ["define_rooms"]),
                ("place_assets", "execute", ["retrieve_assets"]),
                ("validate_layout", "validate", ["place_assets"]),
                ("resolve_collisions", "resolve", ["validate_layout"]),
                ("final_validation", "validate", ["resolve_collisions"]),
            ],
            "interior": [
                ("inspect_rooms", "reason", []),
                ("retrieve_assets", "retrieve", ["inspect_rooms"]),
                ("place_assets", "execute", ["retrieve_assets"]),
                ("validate_layout", "validate", ["place_assets"]),
                ("resolve_collisions", "resolve", ["validate_layout"]),
                ("final_validation", "validate", ["resolve_collisions"]),
            ],
            "structure": [
                ("programme", "reason", []),
                ("retrieve_structural_logic", "retrieve", ["programme"]),
                ("generate_structure", "execute", ["retrieve_structural_logic"]),
                ("validate_structure", "validate", ["generate_structure"]),
            ],
            "drawing": [
                ("freeze_scene", "reason", []),
                ("retrieve_drawing_recipe", "retrieve", ["freeze_scene"]),
                ("retrieve_drawing_assets", "retrieve", ["retrieve_drawing_recipe"]),
                ("prepare_drawing_layers", "execute", ["retrieve_drawing_recipe"]),
                ("configure_projection", "execute", ["prepare_drawing_layers"]),
                ("generate_linework", "execute", ["configure_projection"]),
                ("apply_graphic_styles", "execute", ["generate_linework"]),
                ("create_layout", "execute", ["apply_graphic_styles"]),
                ("export_drawing", "execute", ["create_layout"]),
                ("validate_drawing", "validate", ["export_drawing"]),
            ],
        }
        plan_id = f"plan_{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO generation_plans(
                    plan_id, scene_id, scope, goal, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'pending', ?, ?)
                """,
                (plan_id, scene_id or None, scope, goal.strip(), now, now),
            )
            for position, (step_id, kind, dependencies) in enumerate(templates[scope]):
                connection.execute(
                    """
                    INSERT INTO generation_plan_steps(
                        plan_id, step_id, position, kind, status,
                        depends_on_json, input_refs_json, output_refs_json
                    ) VALUES (?, ?, ?, ?, 'pending', ?, '[]', '[]')
                    """,
                    (plan_id, step_id, position, kind, _json(dependencies)),
                )
        return self.get_generation_plan(plan_id)

    def get_generation_plan(self, plan_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            plan = connection.execute(
                "SELECT * FROM generation_plans WHERE plan_id = ?",
                (plan_id,),
            ).fetchone()
            if not plan:
                return None
            steps = connection.execute(
                """
                SELECT step_id, kind, status, depends_on_json,
                       input_refs_json, output_refs_json
                FROM generation_plan_steps
                WHERE plan_id = ?
                ORDER BY position
                """,
                (plan_id,),
            ).fetchall()
        return {
            "plan_id": plan["plan_id"],
            "scene_id": plan["scene_id"],
            "scope": plan["scope"],
            "goal": plan["goal"],
            "status": plan["status"],
            "steps": [
                {
                    "step_id": step["step_id"],
                    "kind": step["kind"],
                    "status": step["status"],
                    "depends_on": _decode(step["depends_on_json"], []),
                    "input_refs": _decode(step["input_refs_json"], []),
                    "output_refs": _decode(step["output_refs_json"], []),
                }
                for step in steps
            ],
        }

    def update_plan_step(
        self,
        plan_id: str,
        step_id: str,
        status: str,
        input_refs: list[str] | None = None,
        output_refs: list[str] | None = None,
    ) -> dict[str, Any]:
        status = status.lower().strip()
        if status not in {"pending", "running", "completed", "failed", "blocked"}:
            raise ValueError("Unsupported step status.")
        plan = self.get_generation_plan(plan_id)
        if not plan:
            raise KeyError(f"Unknown plan_id: {plan_id}")
        step_map = {step["step_id"]: step for step in plan["steps"]}
        if step_id not in step_map:
            raise KeyError(f"Unknown step_id: {step_id}")
        if status in {"running", "completed"}:
            incomplete = [
                dependency
                for dependency in step_map[step_id]["depends_on"]
                if step_map[dependency]["status"] != "completed"
            ]
            if incomplete:
                raise ValueError(
                    f"Step dependencies are incomplete: {', '.join(incomplete)}"
                )

        with self._connect() as connection:
            connection.execute(
                """
                UPDATE generation_plan_steps
                SET status = ?, input_refs_json = ?, output_refs_json = ?
                WHERE plan_id = ? AND step_id = ?
                """,
                (
                    status,
                    _json(input_refs or []),
                    _json(output_refs or []),
                    plan_id,
                    step_id,
                ),
            )
            statuses = [
                row["status"]
                for row in connection.execute(
                    "SELECT status FROM generation_plan_steps WHERE plan_id = ?",
                    (plan_id,),
                )
            ]
            plan_status = (
                "failed" if "failed" in statuses
                else "blocked" if "blocked" in statuses
                else "completed" if all(item == "completed" for item in statuses)
                else "running" if any(item in {"running", "completed"} for item in statuses)
                else "pending"
            )
            connection.execute(
                "UPDATE generation_plans SET status = ?, updated_at = ? WHERE plan_id = ?",
                (plan_status, _utc_now(), plan_id),
            )
        return self.get_generation_plan(plan_id)

