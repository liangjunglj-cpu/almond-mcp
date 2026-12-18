-- The state database as almond-mcp 0.8.1 creates it (dumped from sqlite_master).
CREATE TABLE assets (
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
CREATE VIRTUAL TABLE asset_fts USING fts5(
    asset_id UNINDEXED,
    search_text,
    tokenize = 'unicode61 remove_diacritics 2'
);
CREATE VIRTUAL TABLE asset_rtree USING rtree(
    asset_rowid,
    min_x, max_x,
    min_y, max_y,
    min_z, max_z
);
CREATE TABLE scenes (
    scene_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    units TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE metadata_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    inventory_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE rooms (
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
CREATE TABLE instances (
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
CREATE VIRTUAL TABLE instance_rtree USING rtree(
    instance_rowid,
    min_x, max_x,
    min_y, max_y,
    min_z, max_z
);
CREATE TABLE scene_revisions (
    scene_id TEXT NOT NULL REFERENCES scenes(scene_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    operation TEXT NOT NULL,
    patch_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (scene_id, revision)
);
CREATE TABLE generation_plans (
    plan_id TEXT PRIMARY KEY,
    scene_id TEXT REFERENCES scenes(scene_id) ON DELETE SET NULL,
    scope TEXT NOT NULL,
    goal TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE generation_plan_steps (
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
CREATE TABLE capsules (
    capsule_id TEXT PRIMARY KEY,
    capability TEXT NOT NULL,
    definition_file TEXT NOT NULL,
    audited INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL DEFAULT '',
    manifest_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_capsules_capability
    ON capsules(capability, audited);
CREATE TABLE validation_runs (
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
, status TEXT NOT NULL DEFAULT '', object_count INTEGER NOT NULL DEFAULT 0, settings_json TEXT NOT NULL DEFAULT '{}');
CREATE INDEX idx_assets_category
    ON assets(category, width_mm, depth_mm, height_mm);
CREATE INDEX idx_instances_scene
    ON instances(scene_id, room_id);
CREATE INDEX idx_rooms_scene
    ON rooms(scene_id);
CREATE INDEX idx_assets_library_category
ON assets(library_id, category, width_mm, depth_mm, height_mm);
