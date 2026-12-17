"""
MCP Server for Rhino AI Plugin (v1.4)

The tools of the MCP server (the environmental ones are in environment_tools.py). Tools return facts,
computations or Rhino actions; docs/tool-surface-audit.md says why each one exists. Names that were merged
away are in old_tools.py: still callable, no longer listed.
"""
import os
import json
import math
import socket
import sqlite3
import struct
import hashlib
import re
import sys
import tempfile
import uuid
import urllib.error
import urllib.request
from pathlib import Path
from typing import Annotated
from fastmcp import FastMCP
from fastmcp.resources import ResourceContent, ResourceResult
from pydantic import Field
from almond_mcp.ghx_parser import GHParser, validate_capsule_manifest
from almond_mcp.retrieval_store import AlmondStore
from almond_mcp.manufacture import laser_cut, print_3d
from almond_mcp.tool_params import AddToRhino, Guids, OutputDir, ReplaceEarlier, one_of
from almond_mcp import asset_passport, asset_loads, block_drawing, bridge_client, clean_blocks, conditioning, drawing_style, exchange, paths, drafting, native_structure, structure_study, design_codes, model_store, structural_references, parametric_library, scene_audit, scene_document, scene_edit

# ── Constants ────────────────────────────────────────────────────────────────

DELIMITER = b'\n<<EOF>>\n'
LIBRARY_DIR = paths.resolve_dir("RHINO_MCP_LIBRARY_DIR")
DRAWING_LIBRARY_DIR = paths.resolve_dir("RHINO_MCP_DRAWING_ASSET_DIR")
DIAGRAM_LIBRARY_DIR = paths.resolve_dir("RHINO_MCP_DIAGRAM_ASSET_DIR")
GENERATED_LIBRARY_DIR = paths.resolve_dir("RHINO_MCP_GENERATED_ASSET_DIR")
DRAWING_RECIPE_DIR = paths.resolve_dir("RHINO_MCP_DRAWING_RECIPE_DIR")
DRAFTING_LIBRARY_DIR = paths.resolve_dir("RHINO_MCP_DRAFTING_DIR")
CAPSULE_LIBRARY_DIR = paths.resolve_dir("RHINO_MCP_CAPSULE_DIR")
MATERIAL_LIBRARY_DIR = paths.resolve_dir("RHINO_MCP_MATERIAL_DIR")
CONSTRUCTION_LIBRARY_DIR = paths.resolve_dir("RHINO_MCP_CONSTRUCTION_DIR")
STRUCTURAL_REFERENCE_DIR = paths.resolve_dir("RHINO_MCP_STRUCTURAL_REFERENCE_DIR")
PARAMETRIC_LIBRARY_DIR = paths.resolve_dir("RHINO_MCP_PARAMETRIC_DIR")
STATE_DB_PATH = paths.resolve_state_db()
BRIDGE_HOST = '127.0.0.1'
BRIDGE_PORT = 5000
CHESTNUT_URL = os.environ.get(
    "CHESTNUT_URL",
    "https://chestnut-mnvo.onrender.com",
).rstrip("/")
print(f"Chestnut publish target: {CHESTNUT_URL}", file=sys.stderr)

# ── MCP Server ───────────────────────────────────────────────────────────────

# Looks things up: changes neither the Rhino document, the scene ledger, nor files the user keeps. Apps may
# run these without asking, and compact mode and the command line sort tools by it (tool_catalogue.py).
READ_ONLY = {"readOnlyHint": True, "openWorldHint": False}

mcp = FastMCP("Almond", instructions=(
    "Almond combines Rhino modelling with a semantic asset library. "
    "For furnishing: search_generated_assets, or recommend_generated_assets for what fits a given space; "
    "inspect get_generated_asset_passport (dimensions, loads, licence, sources) and preview resources; "
    "evaluate_generated_asset_fit, then place_generated_asset "
    "(or place_clean_block for a native, Make2D-clean block when the asset is eligible). "
    "For drawings: get_asset_drawing for pilot views or generate_asset_drawing_views "
    "for a library/custom static GLB; audit_asset_drawing checks them. "
    "search_detail_sources returns candidate directories, not verified construction details. "
    "Register placements in the scene ledger and validate_scene_layout. "
    "To rearrange, add or remove furniture of a scene, do not script it: propose_scene_edit shows the result and any "
    "new collisions first, commit_scene_edit then carries it out as one undo step. "
    "Use measured dimensions, not nominal prompt targets. Usage suggestions are "
    "heuristics and clearances are design allowances, not certified code compliance. "
    "For structure, start from a benchmarked reference: list_structural_references, "
    "analyze_structural_reference (no Rhino needed) to see a correct verdict for the typology, "
    "place_structural_reference to draw it in Rhino, then validate_structure / visualize_structure "
    "on the placed members, and compare. "
    "To teach Grasshopper: list_parametric_definitions, get_parametric_definition for the "
    "lesson steps, then open_parametric_definition to open the annotated canvas. "
    "For climate and environment (EPW weather files): climate_summary and sun_path for the site, "
    "analyze_daylight (annual sDA/ASE/UDI, daylight factor, point-in-time, glare), "
    "analyze_solar_radiation, analyze_thermal (energy and comfort) and thermal_comfort; each accepts "
    "a shoebox room to study without Rhino. Check the returned material classification before "
    "trusting numbers, and show_environment_result to draw a saved run in Rhino. For coursework-style "
    "studies: shadow_study (shadow plans at dates and times), compare_thermal_cases and "
    "compare_daylight_cases (design cases side by side, with CSVs and report charts), comfort_setpoints "
    "(set-points from PMV), en17037_view_out and en17037_sunlight. "
    "The environment tools and the Karamba structural route (engine='karamba'), marked (BETA), are "
    "still under test: present their results to the user as beta, indicative design-stage results. "
    "The native structural engine (the default for validate_structure / visualize_structure) is "
    "stable; its verdicts are still design-stage checks, not code compliance. place_simulation_tutorial "
    "places an annotated example model that shows what each analysis needs."
))

structural_index = structural_references.ReferenceLibrary(STRUCTURAL_REFERENCE_DIR)
parametric_index = parametric_library.ParametricLibrary(PARAMETRIC_LIBRARY_DIR)

# ── Library Indexer ──────────────────────────────────────────────────────────

class LibraryIndexer:
    """Walks the library directory once at startup, building an O(1) lookup index."""

    INDEXED_EXTENSIONS = {'gh', 'ghx', 'json'}

    def __init__(self, directory: str):
        self.directory = directory
        self.index: dict[str, dict[str, str]] = {}
        self._build_index()

    def _build_index(self):
        print(f"Indexing library from: {self.directory}", file=sys.stderr)
        for root, _, files in os.walk(self.directory):
            for file in files:
                ext = file.rsplit('.', 1)[-1].lower() if '.' in file else ''
                if ext in self.INDEXED_EXTENSIONS:
                    logic_id = file.rsplit('.', 1)[0].lower()
                    if logic_id not in self.index:
                        self.index[logic_id] = {}
                    self.index[logic_id][ext] = os.path.join(root, file)
        print(f"Indexed {len(self.index)} unique logic entities.", file=sys.stderr)

    def list_ids(self) -> list[str]:
        """Return sorted list of all indexed logic IDs."""
        return sorted(self.index.keys())


class AssetLibraryIndexer:
    """Indexes one controlled asset manifest and resolves safe local files."""

    def __init__(self, directory: str, library_id: str, label: str):
        self.directory = Path(directory).resolve()
        self.manifest_path = self.directory / "manifest.json"
        self.library_id = library_id
        self.label = label
        self.assets: dict[str, dict] = {}
        self.catalogue_region = ""
        self.catalogue_checked = ""
        self._load()

    def _load(self):
        if not self.manifest_path.is_file():
            print(f"{self.label} manifest not found: {self.manifest_path}", file=sys.stderr)
            return

        with self.manifest_path.open("r", encoding="utf-8") as manifest_file:
            manifest = json.load(manifest_file)

        self.catalogue_region = manifest.get("catalogue_region", "")
        self.catalogue_checked = manifest.get("catalogue_checked", "")
        manifest_library_id = manifest.get("library_id", self.library_id)
        if manifest_library_id != self.library_id:
            print(
                f"Skipping {self.label}: expected library_id {self.library_id}, "
                f"found {manifest_library_id}.",
                file=sys.stderr,
            )
            return
        for asset in manifest.get("assets", []):
            asset_id = str(asset.get("asset_id", "")).strip()
            relative_file = str(asset.get("file", "")).strip()
            if not asset_id or not relative_file:
                continue
            resolved_file = (self.directory / relative_file).resolve()
            try:
                resolved_file.relative_to(self.directory)
            except ValueError:
                print(f"Skipping {self.label} asset outside library root: {asset_id}", file=sys.stderr)
                continue
            record = dict(asset)
            record["library_id"] = self.library_id
            record["_resolved_file"] = str(resolved_file)
            record["file_available"] = resolved_file.is_file()
            if self.library_id == "generated_assets":
                # The wheel ships no generated model files: an asset with verifiable
                # checksums is available and downloads on first use (model_store).
                record["file_local"] = model_store.is_local(record, self.directory)
                record["file_available"] = record["file_local"] or model_store.is_obtainable(record)
            self.assets[asset_id] = record

        print(f"Indexed {len(self.assets)} {self.label} assets.", file=sys.stderr)

    @staticmethod
    def public_record(asset: dict) -> dict:
        return {key: value for key, value in asset.items() if not key.startswith("_")}

    def get(self, asset_id: str) -> dict | None:
        return self.assets.get(asset_id)

    def search(
        self,
        query: str = "",
        category: str = "",
        max_width_mm: float = 0,
        max_depth_mm: float = 0,
        max_height_mm: float = 0,
        exact_dimensions_only: bool = False,
        limit: int = 10,
    ) -> list[dict]:
        query_tokens = set(re.findall(r"[a-z0-9]+", query.lower()))
        category = category.lower().strip()
        results = []

        for asset in self.assets.values():
            if category and asset.get("category", "").lower() != category:
                continue
            if exact_dimensions_only and asset.get("match_status") != "exact_dimensions":
                continue

            dimensions = asset.get("dimensions_mm", {})
            if max_width_mm > 0 and dimensions.get("width", 0) > max_width_mm:
                continue
            if max_depth_mm > 0 and dimensions.get("depth", 0) > max_depth_mm:
                continue
            if max_height_mm > 0 and dimensions.get("height", 0) > max_height_mm:
                continue

            searchable = " ".join([
                asset.get("series", ""),
                asset.get("product", ""),
                asset.get("variant", ""),
                asset.get("category", ""),
                " ".join(asset.get("tags", [])),
            ]).lower()
            score = sum(1 for token in query_tokens if token in searchable)
            if query_tokens and score == 0:
                continue
            results.append((score, asset.get("series", ""), self.public_record(asset)))

        results.sort(key=lambda item: (-item[0], item[1], item[2]["asset_id"]))
        return [item[2] for item in results[:max(1, min(limit, 50))]]


class DrawingRecipeIndexer:
    """Loads audited drawing-style recipes from a controlled directory."""

    def __init__(self, directory: str):
        self.directory = Path(directory).resolve()
        self.recipes: dict[str, dict] = {}
        if not self.directory.is_dir():
            print(f"Drawing recipe directory not found: {self.directory}", file=sys.stderr)
            return
        for recipe_path in sorted(self.directory.glob("*.json")):
            try:
                recipe = json.loads(recipe_path.read_text(encoding="utf-8"))
                recipe_id = str(recipe.get("recipe_id", "")).strip()
                if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", recipe_id):
                    raise ValueError("invalid recipe_id")
                recipe["_source_file"] = str(recipe_path)
                self.recipes[recipe_id] = recipe
            except Exception as exc:
                print(f"Skipping drawing recipe {recipe_path.name}: {exc}", file=sys.stderr)
        print(f"Indexed {len(self.recipes)} drawing recipes.", file=sys.stderr)

    def get(self, recipe_id: str) -> dict | None:
        return self.recipes.get(recipe_id)

    @staticmethod
    def public_record(recipe: dict) -> dict:
        return {key: value for key, value in recipe.items() if not key.startswith("_")}


# Build index once on startup
indexer = LibraryIndexer(LIBRARY_DIR)
drawing_asset_indexer = AssetLibraryIndexer(
    DRAWING_LIBRARY_DIR,
    library_id="drawing_assets",
    label="drawing",
)
diagram_asset_indexer = AssetLibraryIndexer(
    DIAGRAM_LIBRARY_DIR,
    library_id="diagram_assets",
    label="diagram",
)
generated_asset_indexer = AssetLibraryIndexer(
    GENERATED_LIBRARY_DIR,
    library_id="generated_assets",
    label="generated",
)
drawing_recipe_indexer = DrawingRecipeIndexer(DRAWING_RECIPE_DIR)


class MaterialLibrary:
    """Curated PBR material definitions (Materialfiles/manifest.json)."""

    REQUIRED = ("material_id", "name", "category", "base_color",
                "metallic", "roughness", "opacity", "ue_material_slot")

    def __init__(self, directory: str):
        self.directory = Path(directory)
        self.materials: dict[str, dict] = {}
        manifest_path = self.directory / "manifest.json"
        if not manifest_path.is_file():
            print(f"Material manifest missing: {manifest_path}", file=sys.stderr)
            return
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"Material manifest unreadable: {exc}", file=sys.stderr)
            return
        for material in manifest.get("materials", []):
            if not all(key in material for key in self.REQUIRED):
                continue
            self.materials[material["material_id"]] = material
        print(f"Indexed {len(self.materials)} PBR materials.", file=sys.stderr)

    def get(self, material_id: str) -> dict | None:
        return self.materials.get(material_id)

    def list(self, category: str = "", query: str = "") -> list[dict]:
        needle = query.strip().lower()
        results = []
        for material in self.materials.values():
            if category and material["category"] != category:
                continue
            if needle:
                haystack = " ".join([
                    material["material_id"], material["name"],
                    material.get("description", ""),
                    " ".join(material.get("tags", [])),
                ]).lower()
                if needle not in haystack:
                    continue
            results.append(material)
        return results


class ConstructionLibrary:
    """Curated construction-system guidance (Constructionfiles/manifest.json).

    Parameters distilled from Ching, Building Construction Illustrated
    (4th ed.): span ranges, depth rules of thumb, member spacing, and
    assembly notes per construction system, keyed to validate_structure's
    structure_type/material vocabulary and to Materialfiles material_ids."""

    REQUIRED = ("system_id", "name", "category", "structural_material",
                "structure_types", "span_range_m")

    # validate_structure accepts S355 as a steel grade; guidance treats it as Steel.
    MATERIAL_ALIASES = {"s355": "Steel", "steel": "Steel", "concrete": "Concrete",
                        "wood": "Wood", "timber": "Wood", "aluminium": "Aluminium",
                        "aluminum": "Aluminium"}

    def __init__(self, directory: str):
        self.directory = Path(directory)
        self.systems: dict[str, dict] = {}
        self.reference: dict = {}
        self.source = ""
        manifest_path = self.directory / "manifest.json"
        if not manifest_path.is_file():
            print(f"Construction manifest missing: {manifest_path}", file=sys.stderr)
            return
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"Construction manifest unreadable: {exc}", file=sys.stderr)
            return
        self.reference = manifest.get("reference", {})
        self.source = manifest.get("source", "")
        for system in manifest.get("systems", []):
            if not all(key in system for key in self.REQUIRED):
                continue
            self.systems[system["system_id"]] = system
        print(f"Indexed {len(self.systems)} construction systems.", file=sys.stderr)

    def get(self, system_id: str) -> dict | None:
        return self.systems.get(system_id)

    def normalize_material(self, material: str) -> str:
        return self.MATERIAL_ALIASES.get(material.strip().lower(), material.strip())

    def list(self, category: str = "", query: str = "", material: str = "",
             structure_type: str = "") -> list[dict]:
        needle = query.strip().lower()
        wanted_material = self.normalize_material(material) if material else ""
        wanted_type = structure_type.strip().lower()
        results = []
        for system in self.systems.values():
            if category and system["category"] != category:
                continue
            if wanted_material and system["structural_material"] != wanted_material:
                continue
            if wanted_type and wanted_type not in system["structure_types"]:
                continue
            if needle:
                haystack = " ".join([
                    system["system_id"], system["name"], system["category"],
                    system.get("structural_material", ""),
                    " ".join(system.get("tags", [])),
                    " ".join(note for note in system.get("construction_notes", [])),
                    " ".join(element.get("role", "") + " " + element.get("note", "")
                             for element in system.get("elements", [])),
                ]).lower()
                if needle not in haystack:
                    continue
            results.append(system)
        return results

    def assess_span(self, structure_type: str, material: str,
                    span_m: float | None) -> dict:
        """Constructibility cross-check for a validate_structure run: which
        curated systems cover this structure_type/material, does the span sit
        inside a real system's range, and what member depth would it imply."""
        wanted_material = self.normalize_material(material)
        wanted_type = structure_type.strip().lower()
        candidates = [s for s in self.systems.values()
                      if wanted_type in s["structure_types"]
                      and s["structural_material"] == wanted_material]
        check: dict = {
            "source": "Ching, Building Construction Illustrated (4th ed.) - preliminary sizing guidance",
            "matching_systems": [],
            "warnings": [],
        }
        if not candidates:
            check["warnings"].append(
                f"No curated construction system covers structure_type "
                f"'{structure_type}' in {wanted_material}; span plausibility "
                f"not assessed.")
            return check
        span_known = span_m is not None and span_m > 0
        fitting = []
        for system in candidates:
            lo, hi = system["span_range_m"]
            entry = {
                "system_id": system["system_id"],
                "name": system["name"],
                "span_range_m": [lo, hi],
                "bci_ref": system.get("bci_ref", []),
            }
            if span_known and hi > 0:
                entry["fits_span"] = bool(lo <= span_m <= hi)
                depths = []
                for rule in system.get("depth_rules", []):
                    ratio = rule.get("span_ratio", 0)
                    if ratio:
                        depths.append({
                            "element": rule["element"],
                            "suggested_depth_mm": round(span_m * 1000 / ratio),
                            "rule": f"span/{ratio}",
                        })
                if depths:
                    entry["depth_guidance"] = depths
                if entry["fits_span"]:
                    fitting.append(system)
            check["matching_systems"].append(entry)
        if span_known and not fitting:
            spans = ", ".join(
                f"{s['system_id']} ({s['span_range_m'][0]}-{s['span_range_m'][1]} m)"
                for s in candidates if s["span_range_m"][1] > 0)
            check["warnings"].append(
                f"Span {span_m:g} m is outside the typical range of every "
                f"curated {wanted_material} system for '{structure_type}': "
                f"{spans}. The structure may still solve numerically, but as "
                f"drawn it does not correspond to a standard construction "
                f"system - consider a different system, material, or "
                f"intermediate supports.")
        return check


class HistoryLibrary:
    """Curated architectural typology narratives (Historyfiles/manifest.json).

    Distilled from Ching, Jarzombek & Prakash, A Global History of
    Architecture. NARRATION ONLY: entries feed project storytelling and
    typology context; they never drive geometry, sizing, or structural
    decisions - those belong to the construction library."""

    REQUIRED = ("typology_id", "name", "era", "narrative", "gha_ref")

    def __init__(self, directory: str):
        self.directory = Path(directory)
        self.entries: dict[str, dict] = {}
        self.source = ""
        manifest_path = self.directory / "manifest.json"
        if not manifest_path.is_file():
            print(f"History manifest missing: {manifest_path}", file=sys.stderr)
            return
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"History manifest unreadable: {exc}", file=sys.stderr)
            return
        self.source = manifest.get("source", "")
        for entry in manifest.get("entries", []):
            if not all(key in entry for key in self.REQUIRED):
                continue
            self.entries[entry["typology_id"]] = entry
        print(f"Indexed {len(self.entries)} typology narratives.", file=sys.stderr)

    def get(self, typology_id: str) -> dict | None:
        return self.entries.get(typology_id)

    def list(self, query: str = "", construction_system: str = "",
             structure_type: str = "") -> list[dict]:
        needle = query.strip().lower()
        wanted_type = structure_type.strip().lower()
        results = []
        for entry in self.entries.values():
            if construction_system and construction_system not in \
                    entry.get("related_construction_systems", []):
                continue
            if wanted_type and wanted_type not in entry.get("structure_types", []):
                continue
            if needle:
                haystack = " ".join([
                    entry["typology_id"], entry["name"], entry["era"],
                    entry.get("region", ""), entry["narrative"],
                    entry.get("urban_role", ""),
                    " ".join(entry.get("tags", [])),
                    " ".join(p.get("name", "") + " " + p.get("place", "")
                             for p in entry.get("precedents", [])),
                ]).lower()
                if needle not in haystack:
                    continue
            results.append(entry)
        return results


material_library = MaterialLibrary(MATERIAL_LIBRARY_DIR)
construction_library = ConstructionLibrary(CONSTRUCTION_LIBRARY_DIR)
history_library = HistoryLibrary(paths.resolve_dir("RHINO_MCP_HISTORY_DIR"))
retrieval_store = AlmondStore(STATE_DB_PATH)
retrieval_store.sync_assets(
    list(drawing_asset_indexer.assets.values()),
    library_id="drawing_assets",
)
# Retire the legacy supplier catalogue from searchable cache; local files and
# scene history are retained.
retrieval_store.sync_assets([], library_id="ikea")
retrieval_store.sync_assets(
    list(diagram_asset_indexer.assets.values()),
    library_id="diagram_assets",
)
retrieval_store.sync_assets(
    list(generated_asset_indexer.assets.values()),
    library_id="generated_assets",
)


def _sync_capsule_library(store: AlmondStore, capsules_dir: str,
                          library_manifests: list[dict] = (), library_skipped: list[dict] = ()) -> dict:
    """Scan <capsules_dir>/*.capsule.json sidecars, validate each manifest via
    ghx_parser.validate_capsule_manifest, and sync the valid ones into the
    AlmondStore capsule registry together with the parametric library's
    register-verified capsules (ParametricLibrary.capsule_manifests()).

    Invalid manifests are skipped loudly (stderr) rather than aborting startup,
    so one bad sidecar cannot take down the whole capsule library. The absolute
    sidecar path is recorded on each manifest (_manifest_path) so run_gh_definition
    can hand it to the bridge.
    """
    manifests: list[dict] = []
    skipped: list[dict] = list(library_skipped)
    directory = Path(capsules_dir)
    if directory.is_dir():
        for manifest_path in sorted(directory.glob("*.capsule.json")):
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as exc:
                skipped.append({"file": manifest_path.name, "errors": [str(exc)]})
                continue
            errors = validate_capsule_manifest(manifest)
            if errors:
                skipped.append({"file": manifest_path.name, "errors": errors})
                continue
            manifest["_manifest_path"] = str(manifest_path.resolve())
            manifests.append(manifest)
    else:
        print(f"Capsule directory not found: {directory}", file=sys.stderr)

    known = {m["capsule_id"] for m in manifests}
    for manifest in library_manifests:
        errors = validate_capsule_manifest(manifest)
        if manifest.get("capsule_id") in known:
            errors = errors + [f"capsule_id {manifest['capsule_id']!r} already defined in {directory}"]
        if errors:
            skipped.append({"file": Path(manifest.get("_manifest_path", "?")).name, "errors": errors})
            continue
        known.add(manifest["capsule_id"])
        manifests.append(manifest)

    for entry in skipped:
        print(
            f"Skipping capsule manifest {entry['file']}: {entry['errors']}",
            file=sys.stderr,
        )
    synced = store.sync_capsules(manifests)
    print(f"Synced {synced} capsule manifests from {directory}.", file=sys.stderr)
    return {"synced": synced, "skipped": skipped}


capsule_sync_report = _sync_capsule_library(retrieval_store, CAPSULE_LIBRARY_DIR, *parametric_index.capsule_manifests())

# ── TCP Helpers ──────────────────────────────────────────────────────────────

def _send_and_receive(payload_bytes: bytes, timeout: float = 60.0) -> str:
    """Send one request to the Rhino bridge (length-prefixed JSON with this Rhino session's token) and
    return its reply. See almond_mcp.bridge_client."""
    return bridge_client.send(payload_bytes, timeout=timeout, host=BRIDGE_HOST, port=BRIDGE_PORT)


_CAPSULE_GEOMETRY_TYPES = {
    "point", "point[]",
    "curve", "curve[]",
    "mesh", "mesh[]",
    "brep", "brep[]",
}


def _capsule_input_error(port: dict, value) -> str | None:
    """Validate one capsule input value against its manifest port declaration.

    Returns a human-readable error string, or None when the value satisfies the
    contract. Geometry ports must arrive as {"guids": [...]} references to
    objects already in the Rhino document; primitive ports must match their
    declared JSON type exactly.
    """
    name = port.get("name", "?")
    port_type = str(port.get("type", ""))
    units = port.get("units", "")
    units_note = f" (units: {units})" if units else ""

    def _is_number(item) -> bool:
        return (
            isinstance(item, (int, float))
            and not isinstance(item, bool)
            and abs(item) != float("inf")
            and item == item
        )

    if port_type in _CAPSULE_GEOMETRY_TYPES:
        if (
            not isinstance(value, dict)
            or set(value.keys()) != {"guids"}
            or not isinstance(value.get("guids"), list)
            or not value["guids"]
            or not all(isinstance(guid, str) and guid.strip() for guid in value["guids"])
        ):
            return (
                f'{name} ({port_type}) must be a GUID reference of the exact form '
                '{"guids": ["<rhino-object-guid>", ...]} with at least one GUID string, '
                "referencing objects already in the Rhino document."
            )
        return None

    if port_type == "number":
        if not _is_number(value):
            return f"{name} must be a finite number{units_note}."
    elif port_type == "integer":
        if not (isinstance(value, int) and not isinstance(value, bool)):
            return f"{name} must be an integer{units_note}."
    elif port_type == "bool":
        if not isinstance(value, bool):
            return f"{name} must be a boolean."
    elif port_type == "string":
        if not isinstance(value, str):
            return f"{name} must be a string."
    elif port_type == "number[]":
        if not (isinstance(value, list) and all(_is_number(item) for item in value)):
            return f"{name} must be a flat list of finite numbers{units_note}."
    elif port_type == "integer[]":
        if not (
            isinstance(value, list)
            and all(isinstance(item, int) and not isinstance(item, bool) for item in value)
        ):
            return f"{name} must be a flat list of integers{units_note}."
    elif port_type == "string[]":
        if not (isinstance(value, list) and all(isinstance(item, str) for item in value)):
            return f"{name} must be a flat list of strings."
    else:
        return (
            f"{name} declares unsupported type {port_type!r} in its manifest; "
            "fix the capsule sidecar before running it."
        )
    return None


def _slug(value: str) -> str:
    """Create a filesystem/API-safe identifier without losing stable identity."""
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug[:48] or "rhino-asset"


def _post_multipart(url: str, fields: dict[str, str], file_path: str) -> dict:
    """POST a GLB and text fields using only the Python standard library."""
    boundary = f"----AlmondMCP{uuid.uuid4().hex}"
    chunks: list[bytes] = []

    for name, value in fields.items():
        chunks.extend([
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
            value.encode("utf-8"),
            b"\r\n",
        ])

    filename = os.path.basename(file_path)
    with open(file_path, "rb") as glb:
        file_bytes = glb.read()
    chunks.extend([
        f"--{boundary}\r\n".encode(),
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'.encode(),
        b"Content-Type: model/gltf-binary\r\n\r\n",
        file_bytes,
        b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ])

    request = urllib.request.Request(
        url,
        data=b"".join(chunks),
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Chestnut returned HTTP {exc.code}: {detail}") from exc

# ── MCP Tools ────────────────────────────────────────────────────────────────

@mcp.tool(annotations=READ_ONLY)
def get_grasshopper_example(
    logic_id: Annotated[str, Field(description="File name without extension, e.g. catenary; empty lists them all")] = "",
) -> str:
    """
    Reads the user's own folder of Kangaroo2 and Karamba3D example definitions (RHINO_MCP_LIBRARY_DIR; none ship
    with Almond). Without logic_id it lists the files; with one it returns the components, descriptions and
    metadata found in that file. Reference only: nothing is opened or solved. For annotated lessons use
    list_parametric_definitions; for definitions that can run, list_capsules.
    """
    if not logic_id.strip():
        return json.dumps({
            "library_dir": LIBRARY_DIR,
            "total_entries": len(indexer.index),
            "logic_ids": indexer.list_ids(),
        })
    file_map = indexer.index.get(logic_id.lower())

    if not file_map:
        return json.dumps({"error": f"Logic '{logic_id}' not found. "
                                    "Call get_grasshopper_example without an id to see the available ones."})

    # Prioritize GHX > GH > JSON-only
    target_file = file_map.get('ghx') or file_map.get('gh')
    target_json = file_map.get('json')

    # If only a JSON sidecar exists, return it directly
    if target_json and not target_file:
        try:
            with open(target_json, 'r') as f:
                data = json.load(f)
            return json.dumps({"logic_id": logic_id, "source": target_json, "metadata": data})
        except Exception as e:
            return json.dumps({"error": f"Failed to read JSON sidecar: {e}"})

    # Parse via the binary string extractor
    try:
        parser = GHParser(target_file)
        context = parser.parse()
        return context.model_dump_json()
    except Exception as e:
        return json.dumps({"error": f"Failed to parse '{target_file}': {str(e)}"})


# Two libraries with the same record format and the same placement: 3D entourage with line art, and 2D diagrams.
DRAWING_LIBRARIES = {"drawing": "drawing_assets", "diagram": "diagram_assets"}


@mcp.tool(annotations=READ_ONLY)
def search_drawing_assets(
    query: Annotated[str, Field(description="Words to look for; empty lists everything")] = "",
    category: Annotated[str, Field(description="e.g. human_figure, tree, vegetation, vehicle, planter, texture")] = "",
    max_width_mm: Annotated[float, Field(description="0 = any")] = 0,
    max_depth_mm: Annotated[float, Field(description="0 = any")] = 0,
    max_height_mm: Annotated[float, Field(description="0 = any")] = 0,
    limit: Annotated[int, Field(description="At most 50")] = 10,
    offset: Annotated[int, Field(description="Skip this many, for the next page")] = 0,
    library: Annotated[str, Field(description="drawing (3D entourage and line art), diagram (2D SVG, DWG, DXF) "
                                              "or empty for both")] = "",
) -> str:
    """
    Finds entourage and line art for drawings: scale figures, trees, cars, planters, textures and 2D diagram
    symbols. These are community files each user downloads, so check "available" before placing one with
    place_drawing_asset. For furniture, and for people, trees and vehicles that need no separate download, use
    search_generated_assets.
    """
    key = library.strip().lower().removesuffix("_assets")
    if key and key not in DRAWING_LIBRARIES:
        return json.dumps({"status": "error", "message": "library must be drawing, diagram or empty."})
    return json.dumps(retrieval_store.search_assets(
        query=query,
        library_id=DRAWING_LIBRARIES[key] if key else tuple(DRAWING_LIBRARIES.values()),
        category=category,
        max_width_mm=max_width_mm,
        max_depth_mm=max_depth_mm,
        max_height_mm=max_height_mm,
        limit=limit,
        offset=offset,
    ))


def _drawing_asset(asset_id: str, library: str = "") -> dict | None:
    """One drawing or diagram asset. Some ids are in both libraries: the one whose file is here wins."""
    indexers = {"drawing": drawing_asset_indexer, "diagram": diagram_asset_indexer}
    found = [asset for name, index in indexers.items()
             if library in ("", name) and (asset := index.get(asset_id))]
    return next((a for a in found if a.get("file_available")), found[0] if found else None)


@mcp.tool(annotations=READ_ONLY)
def get_drawing_asset(
    asset_id: Annotated[str, Field(description="From search_drawing_assets")],
) -> str:
    """One drawing or diagram asset in full: provenance, dimensions, scale guidance, and whether its file is here."""
    asset = _drawing_asset(asset_id)
    if not asset:
        return json.dumps({
            "status": "error",
            "message": f"Unknown drawing asset_id: {asset_id}",
        })
    return json.dumps({"status": "success", "asset": AssetLibraryIndexer.public_record(asset)})


def _drawn_asset_ids() -> set[str]:
    """Models with a bundled drawing package (get_asset_drawing)."""
    path = Path(DRAFTING_LIBRARY_DIR) / "manifest.json"
    if not path.is_file():
        return set()
    return {a["asset_id"] for a in json.loads(path.read_text(encoding="utf-8")).get("assets", [])}


@mcp.tool(annotations=READ_ONLY)
def search_generated_assets(
    query: Annotated[str, Field(description="Words to look for; empty lists everything")] = "",
    category: Annotated[str, Field(description="e.g. seating, table, bed, storage, vegetation, human_figure")] = "",
    max_width_mm: Annotated[float, Field(description="0 = any")] = 0,
    max_depth_mm: Annotated[float, Field(description="0 = any")] = 0,
    max_height_mm: Annotated[float, Field(description="0 = any")] = 0,
    limit: Annotated[int, Field(description="At most 50")] = 10,
    offset: Annotated[int, Field(description="Skip this many, for the next page")] = 0,
) -> str:
    """
    Looks up library models by words, category or size, or lists them all. Covers furniture, kitchen and sanitary
    fixtures, lighting, site furniture, columns, people, trees and vehicles. Sizes are measured, in mm. Place one
    with place_generated_asset or place_clean_block. For what fits a given space, use recommend_generated_assets.
    """
    page = retrieval_store.search_assets(
        query=query,
        library_id="generated_assets",
        category=category,
        max_width_mm=max_width_mm,
        max_depth_mm=max_depth_mm,
        max_height_mm=max_height_mm,
        limit=limit,
        offset=offset,
    )
    drawn = _drawn_asset_ids()
    for card in page["assets"]:
        card["drawing_ready"] = card["asset_id"] in drawn
    return json.dumps({"library_id": "generated_assets", "license": "CC-BY-4.0", **page})


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def recommend_generated_assets(
    query: str = "", category: str = "", room_type: str = "",
    width_mm: float = 0, depth_mm: float = 0, height_mm: float = 0,
    max_triangles: int = 0, include_clearances: bool = True, limit: int = 5,
) -> dict:
    """Shortlist library models that fit a given space, with the evidence: measured dimensions,
    the space needed with clearances at 0 and 90 degrees, what matched, quality warnings. A
    heuristic starting point, not a design decision. Supply width AND depth of the free rectangle;
    height 0 is unbounded. room_type (e.g. living_room, dining_room, office, bathroom, landscape)
    filters on rooms inferred from labels. To look a model up or browse, use
    search_generated_assets. No Rhino connection needed.
    """
    try:
        return asset_passport.recommend(
            list(generated_asset_indexer.assets.values()), query, category, room_type,
            width_mm, depth_mm, height_mm, max_triangles, include_clearances, limit)
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def get_generated_asset_passport(
    asset_id: Annotated[str, Field(description="From search_generated_assets, e.g. gen-park-bench-1")],
    include_sources: Annotated[bool, Field(description="Add how the model was made: recorded provider and task IDs, "
                                                       "prompt, transformations, evidence gaps")] = False,
) -> dict:
    """One library model in full, with its measured size, clearances, loads and licence. Also nominal
    dimensions, spatial contract, materials, provenance, quality limits and suggested rooms
    (heuristic). The sources are Almond's local record, not a check with the provider."""
    asset = generated_asset_indexer.get(asset_id)
    if not asset:
        return {"status": "error", "message": f"Unknown generated asset_id: {asset_id}"}
    if not asset.get("passport"):
        return {"status": "error", "message": "Library has no passport; upgrade the asset pack."}
    out = {"status": "success", "passport": asset["passport"],
           "file_available": asset.get("file_available", False),
           "file_local": model_store.is_local(asset, Path(GENERATED_LIBRARY_DIR)),
           "preview_uri": f"almond://generated/{asset_id}/preview"}
    try:
        table = asset_loads.LoadTable(_structural_loads_path())
        entry = table.lookup(asset_id, asset.get("category", ""))
        if entry:
            out["structural_loads"] = {**entry, "basis": table.basis}
    except Exception:
        pass
    if include_sources:
        found = _generation_sources(asset_id)
        if found["status"] == "success":
            out["sources"] = found["record"]
        else:
            out["sources_error"] = found["message"]
    return out


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def evaluate_generated_asset_fit(
    asset_id: str, width_mm: float, depth_mm: float, height_mm: float = 0,
    rotation_degrees: float = 0, include_clearances: bool = True,
) -> dict:
    """Check one model's rotated clearance envelope against a rectangle in mm.
    This is a preflight size check, not obstacle detection or code certification.
    Mounting heights and actual scene positions are not evaluated."""
    asset = generated_asset_indexer.get(asset_id)
    if not asset:
        return {"status": "error", "message": f"Unknown generated asset_id: {asset_id}"}
    try:
        return {"status": "success", **asset_passport.evaluate_fit(
            asset, width_mm, depth_mm, height_mm, rotation_degrees, include_clearances)}
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def search_detail_sources(query: str = "") -> dict:
    """Search six curated free architectural source directories offline.
    Returns links, formats and rights notes; no external content is fetched.
    Results are research candidates, not attributed inputs or certified details.
    DETAIL subscription access is not required."""
    data = json.loads((Path(DRAFTING_LIBRARY_DIR)/"sources.json").read_text(encoding="utf-8"))
    terms = set(re.findall(r"[a-z0-9]+", query.lower()))
    matches = []
    for source in data["sources"]:
        haystack = " ".join([source["title"], *source["tags"], *source["formats"]]).lower()
        matched = sorted(t for t in terms if t in haystack)
        if not terms or matched:
            matches.append({**source, "matched_terms": matched})
    matches.sort(key=lambda s: (-len(s["matched_terms"]), s["source_id"]))
    return {"status": "success", "scope": data["scope"], "sources": matches}


def _generated_model_path(asset: dict) -> Path:
    """Local GLB of a generated asset, downloaded and verified on first use
    (the PyPI wheel carries no model files; see model_store)."""
    return model_store.ensure_generated_files(asset, GENERATED_LIBRARY_DIR)["model"]


def _generation_sources(asset_id: str) -> dict:
    """Recorded provider/task IDs, prompt, transformations and evidence gaps (Higgsfield image job IDs
    where recorded before the Meshy stage). Local evidence, not a provider/account verification."""
    path = Path(GENERATED_LIBRARY_DIR)/"source-register.json"
    if not path.exists():
        return {"status": "error", "message": "Source register missing; update the asset pack"}
    data = json.loads(path.read_text(encoding="utf-8"))
    record = next((a for a in data["assets"] if a["asset_id"] == asset_id), None)
    if not record:
        return {"status": "error", "message": "Unknown generated asset ID"}
    asset = generated_asset_indexer.get(asset_id)
    if not asset or record["model_sha256"] != asset["sha256"]:
        return {"status": "error", "message": "Source register is stale for this asset"}
    return {"status": "success", "record": record}


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def get_asset_drawing(asset_id: str) -> dict:
    """Retrieve a bundled pilot drawing package: mm DXF, scaled SVG, A3 SVG sheets and provenance.
    Ten models have precomputed views; use generate_asset_drawing_views for others."""
    root = Path(DRAFTING_LIBRARY_DIR)
    data = json.loads((root/"manifest.json").read_text(encoding="utf-8"))
    record = next((a for a in data["assets"] if a["asset_id"] == asset_id), None)
    if not record:
        return {"status": "error", "message": "No bundled drawing for this asset; generate views on demand"}
    package = (root/record["package"]).resolve()
    package.relative_to(root.resolve())
    manifest = json.loads((package/"drawing.json").read_text(encoding="utf-8"))
    return {"status": "success", "package_dir": str(package), "manifest": manifest,
            "plan_svg_uri": f"almond://generated/{asset_id}/drawing/plan/50"}


@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False})
def generate_asset_drawing_views(asset_id: str = "", source_glb: str = "",
                                 input_units: str = "", up_axis: str = "y",
                                 scales: list[int] | None = None,
                                 source_references: list[dict] | None = None) -> dict:
    """Generate plan/front/right mesh silhouettes with source metadata, full-size DXF,
    scaled SVG and A3 SVG sheets where they fit. Writes a NEW local drawing-runs folder.
    Choose a library asset_id OR an absolute custom source_glb path. Custom files
    REQUIRE input_units mm or m; up_axis y or z. Scales default to [50,100].
    Supports static, uncompressed triangle GLBs only (max 100 MB/250k triangles).
    No hidden lines, inferred construction or product-front recognition.
    Optional item-level source_references require source_id/title/url/publisher/
    locator/accessed_on/relationship/used_for/terms_url. They describe references
    attached to this drawing, never retroactive generation inputs."""
    try:
        if bool(asset_id) == bool(source_glb):
            raise ValueError("Choose exactly one asset_id or source_glb")
        source_record = None
        if asset_id:
            asset = generated_asset_indexer.get(asset_id)
            if not asset:
                raise ValueError("Unknown generated asset ID")
            model = _generated_model_path(asset)
            if drafting.sha(model.read_bytes()) != asset["sha256"]:
                raise ValueError("Source model checksum differs from catalogue")
            record_result = _generation_sources(asset_id)
            if record_result["status"] != "success":
                raise ValueError(record_result["message"])
            source_record = record_result["record"]
            name, units, up = asset["product"], "mm", "y"
        else:
            model = Path(source_glb)
            if not model.is_absolute() or model.suffix.lower() != ".glb":
                raise ValueError("Custom source must be an absolute .glb path")
            if model.stat().st_size > 100_000_000:
                raise ValueError("GLB exceeds 100 MB limit")
            name, units, up = model.stem, input_units, up_axis
            asset_id = "custom-" + drafting.sha(model.read_bytes())[:16].lower()
            source_record = {"evidence_status": "user_supplied_mesh", "generation_history": "not_supplied"}
        output = paths.user_data_dir()/"drawing-runs"/str(uuid.uuid4())
        return drafting.create_package(model, output, asset_id=asset_id, name=name,
            units=units, up_axis=up, scales=[50, 100] if scales is None else scales,
            references=source_references or [], source_record=source_record)
    except (OSError, ValueError, KeyError, IndexError, TypeError, struct.error) as exc:
        return {"status": "error", "message": str(exc)}


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def audit_asset_drawing(package_dir: str, source_glb: str = "") -> dict:
    """Check exported files and whether source geometry changed. Custom packages
    need the current source_glb to check staleness; library assets resolve automatically."""
    try:
        package = Path(package_dir)
        if not package.is_absolute():
            raise ValueError("Supply an absolute package directory")
        manifest = json.loads((package/"drawing.json").read_text(encoding="utf-8"))
        source = Path(source_glb) if source_glb else None
        if source is not None and not source.is_absolute():
            raise ValueError("Supply an absolute source GLB path")
        if source is None:
            asset = generated_asset_indexer.get(manifest["source"]["asset_id"])
            if asset:
                source = _generated_model_path(asset)
        return drafting.audit_package(package, source)
    except (OSError, ValueError, KeyError, IndexError, TypeError, struct.error) as exc:
        return {"status": "error", "message": str(exc)}


@mcp.resource("almond://generated/{asset_id}/sources", mime_type="application/json")
def generation_sources_resource(asset_id: str) -> ResourceResult:
    return ResourceResult([ResourceContent(_generation_sources(asset_id), mime_type="application/json")])


@mcp.resource("almond://generated/{asset_id}/drawing/{view}/{scale}", mime_type="image/svg+xml")
def asset_drawing_resource(asset_id: str, view: str, scale: str) -> ResourceResult:
    if view not in {"plan", "front", "right"} or scale not in {"50", "100"}:
        raise ValueError("Unknown bundled view or scale")
    result = get_asset_drawing(asset_id)
    if result["status"] != "success":
        raise ValueError(result["message"])
    filename = f"{view}-1-{scale}.svg"
    model = generated_asset_indexer.get(asset_id)
    source = _generated_model_path(model) if model else None
    checked = drafting.audit_package(Path(result["package_dir"]), source)
    if checked["status"] != "success":
        raise ValueError("Drawing package is modified or stale")
    return ResourceResult([ResourceContent((Path(result["package_dir"])/filename).read_text(encoding="utf-8"), mime_type="image/svg+xml")])


@mcp.resource("almond://generated/catalogue", mime_type="application/json")
def generated_catalogue_resource() -> ResourceResult:
    """Compact catalogue; retrieve individual passports/previews on demand."""
    return ResourceResult([ResourceContent({"library_id": "generated_assets", "assets": [
        {"asset_id": a["asset_id"], "product": a["product"], "category": a["category"],
         "dimensions_mm": a["dimensions_mm"],
         "passport_uri": f"almond://generated/{a['asset_id']}/passport",
         "preview_uri": f"almond://generated/{a['asset_id']}/preview"}
        for a in generated_asset_indexer.assets.values()]}, mime_type="application/json")])


@mcp.resource("almond://generated/{asset_id}/passport", mime_type="application/json")
def generated_passport_resource(asset_id: str) -> ResourceResult:
    return ResourceResult([ResourceContent(get_generated_asset_passport(asset_id), mime_type="application/json")])


@mcp.resource("almond://generated/{asset_id}/preview", mime_type="image/png")
def generated_preview_resource(asset_id: str) -> ResourceResult:
    """Existing Blender preview for a known catalogue id."""
    if asset_id not in generated_asset_indexer.assets:
        raise ValueError("Unknown generated asset id")
    root = Path(GENERATED_LIBRARY_DIR).resolve()
    preview = (root / "previews" / f"{asset_id}.png").resolve()
    preview.relative_to(root)
    return ResourceResult([ResourceContent(preview.read_bytes(), mime_type="image/png")])


# ── Structural reference library ──────────────────────────────────────────────

def _reference_error(message: str) -> dict:
    return {"status": "error", "message": message}


def _reference_guard():
    if not structural_index.available:
        return _reference_error(f"Structural reference library not found in {STRUCTURAL_REFERENCE_DIR}")
    return None


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def list_structural_references(query: str = "", family: str = "", limit: int = 20) -> dict:
    """List Almond's structural reference library: twelve benchmarked building typologies
    (moment frame, braced tower, Pratt truss, gable portal, portal-frame warehouse,
    double-layer space grid, parabolic arch, L-shaped cantilever, cantilever canopy,
    diagrid tower, Vierendeel girder, a frame on six support types) as parametric line
    models with their benchmark loads. They are the models the native solver is verified
    against (closed forms and OpenSees), so a reference run shows what a correct
    validate_structure result looks like for that typology. query matches titles,
    summaries, what each exercises and the teaching notes (e.g. "truss", "buckling",
    "cantilever"); family is frame, tower, truss, hall, roof, arch or cantilever.
    No Rhino needed."""
    err = _reference_guard()
    if err:
        return err
    return {"status": "success", "library_dir": STRUCTURAL_REFERENCE_DIR,
            **structural_index.search(query, family, limit)}


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def get_structural_reference(reference_id: str, parameters: dict | None = None) -> dict:
    """One reference in full: what it models and exercises, its parameters with ranges and
    defaults, sections, the default study (material, supports, self weight, connections,
    deflection span), how it was verified (closed form, OpenSees), related Karamba
    capsules and parametric definitions, teaching notes, and the model it builds at the
    given parameters: member and node counts, support types, the loads it applies (G and
    Q; wind is dropped) and the nearest validate_structure call for the placed geometry.
    Then analyze_structural_reference to solve it, or place_structural_reference to draw it."""
    err = _reference_guard()
    if err:
        return err
    try:
        entry, params, model, report = structural_references.reference_model(structural_index, reference_id, parameters)
    except KeyError:
        return _reference_error(f"Unknown structural reference id: {reference_id}. Use list_structural_references.")
    except ValueError as exc:
        return _reference_error(str(exc))
    report.pop("built", None)
    study = structural_references.study_settings(entry)
    if study.get("span_m") is None and study.get("span_parameter"):
        study["span_m"] = params[study["span_parameter"]]
    return {"status": "success",
            **{k: v for k, v in entry.items() if k != "builder"},
            "parameters_used": params, "model": report, "study_resolved": study,
            "rhino": structural_references.rhino_study(entry, report, study),
            "model_uri": f"almond://structural/{entry['id']}/model",
            "how_to_use": [
                "analyze_structural_reference(reference_id, parameters) solves it here with the native engine and "
                "compares with the textbook value where one exists.",
                "place_structural_reference(reference_id, parameters, x_mm, y_mm) draws it in Rhino with almond:section, "
                "almond:release and almond:support user text.",
                "validate_structure / visualize_structure on the placed members with the suggested rhino.validate_structure "
                "arguments, and compare with the reference run.",
                "Change one parameter at a time (the teaching notes suggest which) and run again."]}


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def analyze_structural_reference(
    reference_id: str,
    parameters: dict | None = None,
    material: str | None = None,
    fixed_supports: bool | None = None,
    self_weight: bool | None = None,
    connections: str | None = None,
    stability: str | None = None,
    span_m: float | None = None,
    load_kn: float = 0.0,
    floor_load_kn_m2: float = 0.0,
    floor_dead_kn_m2: float = 0.0,
    design_basis: str = "en1990",
    uls_combination: str | None = None,
    design_code: str = "eurocode",
    detail: bool = False,
    fabrication: str = "cold_formed",
) -> dict:
    """Solve a structural reference with Almond's native engine, exactly as validate_structure
    does for Rhino geometry, but from the reference's own model: no Rhino session needed.
    The result has validate_structure's shape (verdict, deflection against the limit,
    utilization, stability with alpha_cr, combinations, warnings, assumptions; members and
    supports with detail=True) plus "reference": the parameters used, counts, the loads
    applied (the benchmark's G and Q loads; wind dropped), the support types, conversion
    notes and "checks", which compare the run with the benchmark frame and, for the Pratt
    truss, portal, arch and L-bracket, with the textbook closed form (method of joints,
    virtual work, the force method, funicular statics). A reference may fail honestly (the
    canopy and diagrid are sizing exercises; the arch goes unstable above about 12 kN/m).

    parameters: a subset of the reference's parameters (see get_structural_reference), e.g.
    {"storeys": 3, "bay": 7.5}. The other arguments override the reference's default study
    and mean what they mean on validate_structure; None keeps the study value. load_kn adds
    an extra variable load shared over the free nodes on top of the reference loads (default
    0); floor loads apply to frames with floor bays. Typed supports (planar references,
    mixed-supports) ignore fixed_supports."""
    err = _reference_guard()
    if err:
        return err
    try:
        return structural_references.analyze(
            structural_index, reference_id, parameters, material=material, fixed_supports=fixed_supports,
            self_weight=self_weight, connections=connections, stability=stability, span_m=span_m,
            load_kn=load_kn, floor_imposed_kn_m2=floor_load_kn_m2, floor_dead_kn_m2=floor_dead_kn_m2,
            design_basis=design_basis, uls_combination=uls_combination, design_code=design_code, detail=detail,
            fabrication=fabrication)
    except KeyError:
        return _reference_error(f"Unknown structural reference id: {reference_id}. Use list_structural_references.")
    except (ValueError, TypeError) as exc:
        return _reference_error(str(exc))


@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False})
def place_structural_reference(
    reference_id: str,
    parameters: dict | None = None,
    x_mm: float = 0.0,
    y_mm: float = 0.0,
    z_mm: float = 0.0,
    layer: str = "",
    lateral_restraints: bool = False,
) -> dict:
    """Draw a structural reference in Rhino (through the bridge): one line per member with
    almond:section (and almond:release for bars and pinned ends) user text, one point per
    support with almond:support user text, on its own layer, in the document's units, with
    the reference origin at (x_mm, y_mm, z_mm). Returns the GUIDs (members first, in the
    reference's member order, then supports) and rhino.validate_structure, the nearest
    validate_structure arguments: the bridge exports geometry, sections, releases and
    support points but not loads, so the reference's variable loads become one load_kn.
    The bridge (almondbridge 0.8.0 and later) reads almond:support on the support points, so
    validate_structure applies each point's own type. lateral_restraints=True also places the
    lateral-y restraint points of a planar reference (Pratt truss, portal, arch, Vierendeel);
    leave it False for an older bridge, which ignores almond:support and would make every point
    a full support."""
    err = _reference_guard()
    if err:
        return err
    try:
        entry, params, model, report = structural_references.reference_model(
            structural_index, reference_id, parameters, lateral_restraints=bool(lateral_restraints))
        built = report.pop("built")
        script = structural_references.place_script(entry, model, built, x_mm, y_mm, z_mm, layer)
    except KeyError:
        return _reference_error(f"Unknown structural reference id: {reference_id}. Use list_structural_references.")
    except ValueError as exc:
        return _reference_error(str(exc))
    raw = execute_rhino_script(script)
    try:
        result = json.loads(raw)
    except (TypeError, ValueError):
        result = {"status": "error", "message": str(raw)[:500]}
    if result.get("status") != "success":
        return {"status": "error", "message": "Rhino could not draw the reference", "bridge": result}
    guids = list(result.get("guids") or [])
    n_members = len(model["members"])
    n_supports = len(model.get("supports") or model.get("anchor_points") or [])
    study = structural_references.study_settings(entry)
    if study.get("span_m") is None and study.get("span_parameter"):
        study["span_m"] = params[study["span_parameter"]]
    return {"status": "success", "reference_id": entry["id"], "title": entry["title"], "parameters_used": params,
            "layer": (layer or f"Almond Reference {entry['id']}").strip(),
            "guids": guids, "member_guids": guids[:n_members], "support_guids": guids[n_members:],
            "members": n_members, "supports": n_supports, "objects_created": len(guids),
            "support_types": report["supports"], "loads_not_drawn": report["loads"],
            "rhino": structural_references.rhino_study(entry, report, study),
            "next": "validate_structure(guids=member_guids + support_guids, **rhino.validate_structure), or "
                    "visualize_structure on the same GUIDs; compare with analyze_structural_reference."}


@mcp.resource("almond://structural/catalogue", mime_type="application/json")
def structural_catalogue_resource() -> ResourceResult:
    """Compact catalogue of the structural reference library."""
    return ResourceResult([ResourceContent(list_structural_references(limit=1000), mime_type="application/json")])


@mcp.resource("almond://structural/{reference_id}/model", mime_type="application/json")
def structural_model_resource(reference_id: str) -> ResourceResult:
    """The reference's conditioned line model at its default parameters: the JSON validate_structure analyses
    (members with sections and releases, typed supports or anchor points, G/Q loads)."""
    try:
        _, _, model, _ = structural_references.reference_model(structural_index, reference_id)
    except KeyError:
        raise ValueError("Unknown structural reference id")
    return ResourceResult([ResourceContent(model, mime_type="application/json")])


# ── Parametric (Grasshopper) teaching library ────────────────────────────────

def _parametric_error(message: str) -> dict:
    return {"status": "error", "message": message}


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def list_parametric_definitions(query: str = "", category: str = "", level: str = "", limit: int = 20) -> dict:
    """List the annotated parametric teaching library: openly licensed architectural
    Grasshopper definitions (facades, structure, massing, site, landscape) reorganised
    for learning. Each canvas reads left to right: README, green INPUTS with named
    sliders, numbered explained steps, blue RESULT to bake. Upstream logic is unchanged.
    query matches titles, summaries, steps and concepts (e.g. "attractor", "loft",
    "Isotrim"); level is beginner, intermediate or advanced. No Rhino needed."""
    if not parametric_index.available:
        return _parametric_error(f"Parametric library not found in {PARAMETRIC_LIBRARY_DIR}")
    return {"status": "success", "library_dir": PARAMETRIC_LIBRARY_DIR, **parametric_index.search(query, category, level, limit)}


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def get_parametric_definition(definition_id: str) -> dict:
    """Get one teaching definition: what it models, numbered how-to-use steps, the
    concepts it teaches, each canvas step with its explanation, inputs, plugin and
    script notes, the local .ghx path (integrity-checked against the source register),
    the upstream author, commit and licence. Use the steps to walk a learner through
    the canvas after open_parametric_definition."""
    try:
        return {"status": "success", **parametric_index.details(definition_id)}
    except KeyError:
        return _parametric_error(f"Unknown parametric definition id: {definition_id}")
    except (OSError, ValueError) as exc:
        return _parametric_error(str(exc))


@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False})
def open_parametric_definition(definition_id: str) -> dict:
    """Open a teaching definition in Rhino's Grasshopper editor through the bridge
    (Rhino 8 with almondbridge running). Only library files that match the source
    register can be opened. Opening solves the definition and adds its preview to
    the viewport; nothing is baked. The Voronoi screen's script toggle is saved off."""
    try:
        path = parametric_index.verify(definition_id)
    except KeyError:
        return _parametric_error(f"Unknown parametric definition id: {definition_id}")
    except (OSError, ValueError) as exc:
        return _parametric_error(str(exc))
    try:
        # Rhino opens a staged copy: a PyPI install keeps the library under user_data_dir (paths.rhino_readable)
        rhino_path = paths.rhino_readable(path)
    except OSError as exc:
        return _parametric_error(str(exc))
    raw = execute_rhino_script(parametric_library.open_in_grasshopper_script(rhino_path))
    try:
        result = json.loads(raw)
    except (TypeError, ValueError):
        result = {"status": "error", "message": str(raw)[:500]}
    if result.get("status") != "success":
        return {"status": "error", "message": "Rhino could not open the definition", "bridge": result,
                "definition_path": str(path)}
    return {"status": "success", "definition_id": definition_id, "definition_path": str(path),
            "next": "Read the README panel, then change the green INPUTS and follow the numbered steps."}


@mcp.resource("almond://parametric/catalogue", mime_type="application/json")
def parametric_catalogue_resource() -> ResourceResult:
    """Compact catalogue of the parametric teaching library."""
    return ResourceResult([ResourceContent(list_parametric_definitions(limit=1000), mime_type="application/json")])


@mcp.resource("almond://parametric/{definition_id}/preview", mime_type="image/png")
def parametric_preview_resource(definition_id: str) -> ResourceResult:
    """Canvas layout preview rendered from the definition's XML (nothing solved)."""
    try:
        return ResourceResult([ResourceContent(parametric_index.preview(definition_id), mime_type="image/png")])
    except KeyError:
        raise ValueError("Unknown parametric definition id")


@mcp.resource("almond://parametric/{definition_id}/lesson", mime_type="application/json")
def parametric_lesson_resource(definition_id: str) -> ResourceResult:
    return ResourceResult([ResourceContent(get_parametric_definition(definition_id), mime_type="application/json")])


@mcp.tool(annotations=READ_ONLY)
def get_drawing_recipe(
    recipe_id: Annotated[str, Field(description="e.g. light_section_v1; empty lists the recipes")] = "",
) -> str:
    """Lists the drawing recipes that apply_drawing_style can set up, or returns one in full. One recipe holds its
    layers, lineweights, projection, style rules and export settings."""
    if not recipe_id.strip():
        recipes = []
        for known_id, recipe in sorted(drawing_recipe_indexer.recipes.items()):
            recipes.append({
                "recipe_id": known_id,
                "name": recipe.get("name"),
                "description": recipe.get("description"),
                "projection": recipe.get("projection", {}).get("type"),
                "recommended_scales": recipe.get("recommended_scales", []),
            })
        return json.dumps({"total": len(recipes), "recipes": recipes})
    recipe = drawing_recipe_indexer.get(recipe_id)
    if not recipe:
        return json.dumps({
            "status": "error",
            "message": f"Unknown drawing recipe_id: {recipe_id}",
        })
    return json.dumps({
        "status": "success",
        "recipe": drawing_recipe_indexer.public_record(recipe),
    })


@mcp.tool(annotations=READ_ONLY)
def get_retrieval_status() -> str:
    """Returns compact diagnostics for the local structured retrieval system."""
    return json.dumps({
        "status": "ready",
        "database": STATE_DB_PATH,
        "asset_index": retrieval_store.asset_stats(),
        "drawing_asset_index": retrieval_store.asset_stats("drawing_assets"),
        "generated_asset_index": retrieval_store.asset_stats("generated_assets"),
        "drawing_recipes": len(drawing_recipe_indexer.recipes),
        "retrieval": ["sqlite", "fts5", "rtree"],
        "embedding_adapter": "not_configured",
    })


@mcp.tool()
def create_design_scene(
    name: Annotated[str, Field(description="Name of the house, apartment or layout.")],
    units: Annotated[str, Field(description="Units the project is discussed in: mm, cm, m, in or ft. Tools always take mm.")] = "mm",
) -> str:
    """
    Creates a scene: a lasting handle for the rooms and furniture of one
    layout. The first room or placement saves it in the open Rhino document, so
    the scene travels with the .3dm (sync_scene reads it back).
    """
    try:
        return json.dumps({
            "status": "success",
            "scene": retrieval_store.create_scene(name=name, units=units),
        })
    except Exception as exc:
        return json.dumps({"status": "error", "message": str(exc)})


@mcp.tool(annotations=READ_ONLY)
def get_design_scene(
    scene_id: Annotated[str, Field(description="Scene handle from create_design_scene or sync_scene.")],
    list_items: Annotated[bool, Field(description="Also list the rooms and every item: id, asset, pose, room and lock.")] = False,
) -> str:
    """
    Returns a short scene summary: name, number of rooms and instances, and the document it was last read from.
    With list_items, also what is in it, as it stands in the open document when that is the scene's, else as last
    recorded ("listed_from").
    """
    scene = retrieval_store.get_scene(scene_id)
    if not scene:
        return json.dumps({"status": "error", "message": f"Unknown scene_id: {scene_id}"})
    result = {"status": "success", "scene": scene}
    if list_items:
        state = retrieval_store.scene_state(scene_id)
        plan, reason = _scene_as_drawn(state)
        layout = plan["layout"] if plan else state
        result.update(
            listed_from="open_document" if plan else "ledger_only", **({} if plan else {"reason": reason}),
            rooms=[{k: room[k] for k in ("room_id", "name", "bounds_mm")} for room in layout["rooms"].values()],
            items=[{"instance_id": i, "asset_id": row["asset_id"], **row["pose"], "room_id": row["room_id"],
                    "locked": row["locked"], **({} if row["guids"] else {"planned": True})}
                   for i, row in layout["instances"].items()])
    return json.dumps(result)


@mcp.tool()
def upsert_design_room(
    scene_id: Annotated[str, Field(description="Scene handle.")],
    name: Annotated[str, Field(description="Room name, unique in the scene.")],
    bounds_mm: Annotated[list[float], Field(description="[min_x, min_y, min_z, max_x, max_y, max_z] in world millimetres.")],
    room_id: Annotated[str, Field(description="Room to change. Empty: the room with this name, or a new one.")] = "",
) -> str:
    """
    Creates or updates a room of the scene, as a box, in the ledger and in the
    open Rhino document. A room drawn in Rhino and marked with define_room needs
    no call: sync_scene and validate_scene_layout read it, and its geometry sets
    the bounds of a scene room with the same name.
    """
    try:
        result = retrieval_store.upsert_room(
            scene_id=scene_id,
            name=name,
            bounds_mm=bounds_mm,
            room_id=room_id,
        )
        state = retrieval_store.scene_state(scene_id)
        room_id = result["room_id"]
        result["document"] = _save_to_document(
            scene_id, {**scene_document.scene_entry(state["name"], state["units"]),
                       **scene_document.room_entry(state["rooms"][room_id])}, [], rooms=[room_id])
        return json.dumps({"status": "success", **result})
    except Exception as exc:
        return json.dumps({"status": "error", "message": str(exc)})


@mcp.tool()
def register_scene_instance(
    scene_id: Annotated[str, Field(description="Scene handle.")],
    asset_id: Annotated[str, Field(description="Library asset the item is made of.")],
    x_mm: Annotated[float, Field(description="World X of the asset's bottom centre.")],
    y_mm: Annotated[float, Field(description="World Y of the asset's bottom centre.")],
    z_mm: Annotated[float | None, Field(description="World Z of its underside. Empty: the floor of its room, else 0.")] = None,
    rotation_degrees: Annotated[float, Field(description="Rotation about world Z, counter-clockwise.")] = 0,
    scale: Annotated[float, Field(description="Uniform scale; 1 is true size.")] = 1,
    room_id: Annotated[str, Field(description="Room it belongs to; validate_scene_layout reports it when it stands outside.")] = "",
    instance_id: Annotated[str, Field(description="Instance to change. Empty: a new one.")] = "",
    locked: Annotated[bool, Field(description="Marks an item that should stay where it is.")] = False,
    rhino_guid: Annotated[str, Field(description="Rhino object this item already is, if any. Empty: a planned item.")] = "",
) -> str:
    """
    Registers an item in the scene, or changes one. Without rhino_guid it is a
    planned item: checked by validate_scene_layout and saved in the document, but
    not drawn. place_generated_asset and place_clean_block register what they
    place when given a scene_id, so they need no call here. This never moves
    Rhino geometry: an item that has an object is where the object is.
    """
    try:
        if rhino_guid.strip() and not scene_document.as_guid(rhino_guid.strip()):
            raise ValueError(f"rhino_guid is not a Rhino object id: {rhino_guid}")
        result = retrieval_store.upsert_instance(
            scene_id=scene_id,
            asset_id=asset_id,
            x_mm=x_mm,
            y_mm=y_mm,
            z_mm=z_mm,
            rotation_degrees=rotation_degrees,
            scale=scale,
            room_id=room_id,
            instance_id=instance_id,
            locked=locked,
            rhino_guid=rhino_guid.strip(),
        )
        result["document"] = _save_instance(scene_id, result["instance_id"])
        return json.dumps({"status": "success", **result})
    except Exception as exc:
        return json.dumps({"status": "error", "message": str(exc)})


@mcp.tool()
def remove_scene_instance(
    scene_id: Annotated[str, Field(description="Scene handle.")],
    instance_id: Annotated[str, Field(description="Instance to take out of the scene.")],
) -> str:
    """
    Takes an item out of the scene (kept in a revision record). Its Rhino object
    stays, tagged as belonging to no scene so that syncing does not add it again.
    To delete furniture, delete the object in Rhino and call sync_scene.
    """
    try:
        result = retrieval_store.remove_instance(scene_id, instance_id)
        result["document"] = _save_to_document(
            scene_id, {f"planned:{instance_id}": ""}, instances=[instance_id],
            stamps=[{"guid": g, "instance_id": instance_id, "tags": scene_document.UNTRACK} for g in result["rhino_guids"]])
        return json.dumps({"status": "success", **result})
    except Exception as exc:
        return json.dumps({"status": "error", "message": str(exc)})


@mcp.tool()
def remove_design_room(
    scene_id: Annotated[str, Field(description="Scene handle.")],
    room_id: Annotated[str, Field(description="Room to remove.")],
) -> str:
    """
    Removes a room from the scene, in the ledger and the open document. Its
    furniture stays, without a room. A room marked on Rhino objects comes back on
    the next sync: clear it with define_room(remove=True) instead.
    """
    try:
        result = retrieval_store.remove_room(scene_id, room_id)
        result["document"] = _save_to_document(scene_id, {f"room:{room_id}": ""}, [], rooms=[room_id])
        return json.dumps({"status": "success", **result})
    except Exception as exc:
        return json.dumps({"status": "error", "message": str(exc)})


def _rhino_answers() -> bool:
    return bridge_client.listening(BRIDGE_HOST, BRIDGE_PORT)


def _read_open_document(guids=(), timeout: float = 60.0) -> dict:
    """scene_document.read_document on the live bridge, failing at once when Rhino is closed."""
    if not _rhino_answers():
        raise scene_document.DocumentUnavailable("Rhino is not running, or the Almond bridge is not loaded in it")
    return scene_document.read_document(_send_and_receive, guids, timeout)


def _linked_guids(state: dict) -> list[str]:
    return [guid for row in state["instances"].values() for guid in row["guids"]]


def _save_to_document(scene_id: str, entries: dict, stamps: list[dict], *, rooms=(), instances=(),
                      document_key: str = "") -> dict:
    """Write scene record entries and object tags to the open document as one undo step. What cannot be written
    stays marked in the ledger and goes out with the next sync_scene."""
    later = "The ledger has the change; sync_scene writes it to the document."
    if not _rhino_answers():
        return {"saved": False, "reason": f"Rhino is not running. {later}"}
    source = retrieval_store.scene_state(scene_id)
    report_path = paths.exchange_dir() / f"scene_{uuid.uuid4().hex}.txt"
    try:
        script = scene_document.stamp_script(
            scene_id, entries, stamps, str(report_path), document_key=document_key,
            known_key=source["document_key"], bind=source["document_key"] is None and not source["legacy"])
        reply = json.loads(_send_and_receive(
            json.dumps({"type": "execute", "script": script}).encode("utf-8"), timeout=60.0))
        if reply.get("status") != "success":
            return {"saved": False, "reason": f"{reply.get('message') or 'Rhino refused the script.'} {later}"}
        report = scene_document.parse_report(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, AttributeError) as exc:
        return {"saved": False, "reason": f"Rhino could not be reached ({exc}). {later}"}
    finally:
        report_path.unlink(missing_ok=True)
    if report["outcome"] != "saved":
        last = f" (last one: {source['document_name']})" if source["document_name"] else ""
        return {"saved": False, "document": report["document_name"],
                "reason": f"The open document does not hold this scene{last}. {later}"}
    missed = set(report["not_tagged"])
    failed = {s.get("instance_id") for s in stamps if s["guid"] in missed}
    retrieval_store.document_saved(scene_id, report["document_key"], report["document_name"], list(rooms),
                                   [i for i in instances if i not in failed])
    return {"saved": True, "document": report["document_name"],
            **({"objects_not_found": sorted(missed)} if missed else {})}


def _save_instance(scene_id: str, instance_id: str) -> dict:
    """Write one ledger row to the document: tags on its objects, or a planned item in the scene record."""
    state = retrieval_store.scene_state(scene_id)
    row = state["instances"][instance_id]
    entries = scene_document.scene_entry(state["name"], state["units"])
    if row["room_id"] in state["rooms"]:
        entries.update(scene_document.room_entry(state["rooms"][row["room_id"]]))
    entries.update({f"planned:{instance_id}": ""} if row["guids"] else scene_document.planned_entry(row))
    stamps = [{"guid": guid, "instance_id": instance_id,
               "tags": {**scene_document.instance_tags(scene_id, row), "instance_guid": "@self"}} for guid in row["guids"]]
    return _save_to_document(scene_id, entries, stamps, rooms=[row["room_id"]], instances=[instance_id])


def _known_scene(scene_id: str) -> dict:
    state = retrieval_store.scene_state(scene_id)
    if not state["exists"]:
        raise ValueError(f"Unknown scene_id: {scene_id} (create_design_scene, or sync_scene for one kept in the document)")
    return state


def _placement_scene(scene_id: str, room_id: str) -> dict | None:
    """The ledger state a placement registers into (None without a scene_id). ValueError says why it cannot."""
    if not scene_id:
        if room_id:
            raise ValueError("room_id needs the scene_id it belongs to.")
        return None
    state = _known_scene(scene_id)
    if room_id and room_id not in state["rooms"]:
        raise ValueError("room_id does not belong to the scene.")
    document = _read_open_document(_linked_guids(state))
    if scene_document.holds(state, document) is False:
        raise ValueError(f"The open document ({document['name']}) does not hold scene {scene_id}, which is kept in "
                         f"{state['document_name']}. Open that document, or place without scene_id.")
    return {**state, "open_document": document}


def _new_row(state: dict, asset_id: str, room_id: str, locked: bool, pose: dict) -> tuple[dict, dict]:
    """(ledger row to be, scene record entries) for a placement into a scene."""
    row = {"instance_id": f"instance_{uuid.uuid4().hex[:12]}", "asset_id": asset_id, "room_id": room_id or None,
           "locked": locked, "pose": pose}
    entries = scene_document.scene_entry(state["name"], state["units"])
    if room_id:
        entries.update(scene_document.room_entry(state["rooms"][room_id]))
    return row, entries


def _register_placement(state: dict, row: dict, guids: list[str]) -> dict:
    """Ledger row for objects Rhino just placed and tagged."""
    pose, document = row["pose"], state["open_document"]
    result = retrieval_store.upsert_instance(
        scene_id=state["scene_id"], asset_id=row["asset_id"], room_id=row["room_id"] or "", locked=row["locked"],
        instance_id=row["instance_id"], rhino_guid=guids[0], metadata={"document": {"guids": guids}}, **pose)
    retrieval_store.document_saved(state["scene_id"], document["document_key"], document["name"], [row["room_id"]],
                                   [row["instance_id"]])
    return {"scene_id": state["scene_id"], "instance_id": row["instance_id"], "revision": result["revision"],
            "next_step": "validate_scene_layout"}


def _sync_report(plan: dict, detail_limit: int) -> dict:
    counts: dict[str, int] = {}
    for item in plan["differences"]:
        counts[item["change"]] = counts.get(item["change"], 0) + 1
    limit = max(1, min(int(detail_limit), 500))
    return {
        "scene_id": plan["scene_id"], "document": plan["document"]["name"], "document_units": plan["document"]["units"],
        "differences": plan["differences"][:limit], "difference_counts": counts,
        **({"omitted_differences": len(plan["differences"]) - limit} if len(plan["differences"]) > limit else {}),
        **({"planned_instances": plan["planned"]} if plan["planned"] else {}),
        **({"hidden_instances": plan["hidden"]} if plan["hidden"] else {}),
        **({"not_tracked_guids": plan["not_tracked"][:limit]} if plan["not_tracked"] else {}),
        **({"notes": plan["notes"]} if plan["notes"] else {}),
    }


@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False})
def sync_scene(
    scene_id: Annotated[str, Field(description="Scene to update. Empty: the scene kept in the open document; a document "
                                               "with placed furniture but no scene gets a new one.")] = "",
    dry_run: Annotated[bool, Field(description="Only list the differences; change neither the ledger nor the document.")] = False,
    detail_limit: Annotated[int, Field(description="Most differences to list (1-500); the counts are always complete.")] = 50,
) -> dict:
    """
    Makes the scene ledger match the open Rhino document, after furniture was
    moved, copied, deleted or pasted there, or a .3dm arrived from another
    computer. Position, rotation and scale are read from the objects. Planned
    items without a Rhino object are kept. Also saves the scene's rooms and
    planned items in the document and tags its furniture, as one undo step;
    geometry is never changed. Changed ledger rows are kept in a revision.
    """
    try:
        scene_id = scene_id.strip()
        if scene_id:
            state = retrieval_store.scene_state(scene_id)
            document = _read_open_document(_linked_guids(state))
        else:
            document = _read_open_document()
            found = scene_document.scenes_in(document) or retrieval_store.find_scenes(
                document["document_key"], [o["id"] for o in document["objects"]])
            if len(found) > 1:
                return {"status": "error", "scene_ids": sorted(found), "document": document["name"],
                        "message": "This document holds several scenes; pass one scene_id."}
            if not found and not any(o["tags"].get("asset_id") for o in document["objects"]):
                return {"status": "error", "document": document["name"],
                        "message": "The open document holds no Almond scene and no placed library object."}
            scene_id = next(iter(found), "")
            state = retrieval_store.scene_state(scene_id or f"scene_{uuid.uuid4().hex[:12]}")
            if state["exists"]:
                document = _read_open_document(_linked_guids(state))
        there = scene_document.holds(state, document)
        if not state["exists"] and scene_id and not there:
            return {"status": "error", "message": f"Unknown scene_id: {scene_id} (not in the ledger, nor in {document['name']})."}
        if there is False:
            return {"status": "error", "document": document["name"], "message":
                    f"The open document holds nothing of this scene, which was last read from {state['document_name']}. "
                    "Nothing was changed. Open that document, or create a scene for this one."}
        plan = scene_document.plan_sync(state, document, retrieval_store.get_asset)
        report = {"status": "success", "dry_run": dry_run, "in_sync": not plan["differences"], **_sync_report(plan, detail_limit)}
        if dry_run:
            return {**report, "scene_id": report["scene_id"] if scene_id else None,
                    "document_updates": len(plan["entries"]) + len(plan["stamps"]),
                    **({"would_create_scene": plan["create_scene"]["name"]} if plan["create_scene"] else {})}
        report["revision"] = retrieval_store.apply_document_plan(plan)
        if plan["entries"] or plan["stamps"]:
            report["saved_to_document"] = _save_to_document(
                state["scene_id"], plan["entries"], plan["stamps"], rooms=plan["pending"]["rooms"],
                instances=plan["pending"]["instances"], document_key=document["document_key"])
        return report
    except (scene_document.DocumentUnavailable, ValueError, KeyError) as exc:
        return {"status": "error", "message": str(exc).strip("'")}


def _scene_as_drawn(state: dict) -> tuple[dict | None, str]:
    """(plan_sync plan for the open document, "") or (None, why the ledger has to do)."""
    try:
        document = _read_open_document(_linked_guids(state), timeout=30.0)
    except scene_document.DocumentUnavailable as exc:
        return None, f"The open document was not read: {exc}."
    there = scene_document.holds(state, document)
    plan = scene_document.plan_sync(state, document, retrieval_store.get_asset) if there is not False else None
    # Never saved to a document: take this one for its document only if registered items stand in it.
    if there is None and not any(d["change"] == "linked" and "from" not in d for d in plan["differences"]):
        plan = None
    if plan:
        return plan, ""
    reason = f"The open document ({document['name']}) does not hold this scene"
    return None, reason + ("." if state["document_key"] else " yet; sync_scene links the two.")


@mcp.tool(annotations=READ_ONLY)
def validate_scene_layout(
    scene_id: Annotated[str, Field(description="Scene handle from create_design_scene or sync_scene.")],
    detail_limit: Annotated[int, Field(description="Most collisions and most outside-room items to list (1-500).")] = 50,
) -> str:
    """
    Checks a scene for overlapping furniture and items outside their room
    (bounding boxes, rooms as boxes). When Rhino is open with the scene's
    document, the furniture is checked where it stands now, without saving
    anything; otherwise the stored ledger is checked. "checked" says which
    ("open_document" or "ledger_only"), with the reason, and whether the ledger
    matches the document. sync_scene saves what differs.
    """
    try:
        state = retrieval_store.scene_state(scene_id)
        if not state["exists"]:
            raise KeyError(f"Unknown scene_id: {scene_id}. sync_scene loads a scene kept in the open document.")
        plan, reason = _scene_as_drawn(state)
        result = retrieval_store.validate_scene(scene_id, limit=detail_limit, plan=plan)
        if plan:
            report = _sync_report(plan, detail_limit)
            differ = bool(plan["differences"])
            result.update(
                checked="open_document", document=report["document"], ledger_matches_document=not differ,
                **({"ledger_differences": report["difference_counts"],
                    "next_step": "sync_scene saves these differences to the ledger."} if differ else {}),
                **{k: report[k] for k in ("planned_instances", "hidden_instances", "not_tracked_guids", "notes") if k in report})
        else:
            linked = bool(_linked_guids(state)) or state["legacy"]
            result.update(checked="ledger_only", reason=reason, ledger_matches_document=None,
                          document=state["document_name"], synced_at=state["synced_at"])
            if linked:
                result["warning"] = ("This is the layout as last recorded, not as drawn: furniture moved, copied or deleted in "
                                     "Rhino since then is not in it.")
        return json.dumps({"status": "success", **result})
    except Exception as exc:
        return json.dumps({"status": "error", "message": str(exc).strip("'\"")})


def _editable_scene(scene_id: str) -> tuple[dict, dict]:
    """(ledger state, open document) of a scene that can be edited through a proposal; ValueError says why not."""
    state = _known_scene(scene_id)
    document = _read_open_document(_linked_guids(state))
    if scene_document.holds(state, document) is False:
        raise ValueError(f"The open document ({document['name']}) does not hold scene {scene_id}, which is kept in "
                         f"{state['document_name']}. Open that document.")
    if not document["reads_scene_record"]:
        raise ValueError("Scene edits need almondbridge 0.9 or newer; update almondbridge and restart Rhino.")
    if state["legacy"] or state["pending"]["rooms"] or state["pending"]["instances"]:
        raise ValueError("The ledger holds changes the document does not have yet. Call sync_scene for this scene first.")
    return state, document


def _preview_edits(state: dict, document: dict, edits: list[dict]) -> dict:
    return scene_edit.preview(state, document, edits, retrieval_store.get_asset,
                              lambda plan: retrieval_store.validate_scene(state["scene_id"], limit=None, plan=plan))


def _placeable(edits: list[dict]) -> dict[str, tuple[dict, dict]]:
    """{asset_id: (plan, contract)} for the assets a proposal places; ValueError when one cannot be."""
    blocks = {}
    for asset_id in {e["asset_id"] for e in edits if e["action"] == "place"}:
        asset = generated_asset_indexer.get(asset_id)
        if not asset:
            raise ValueError(f"Unknown generated asset_id: {asset_id}")
        try:
            blocks[asset_id] = _clean_block(asset)
        except _NoCleanBlock as exc:
            raise ValueError(f"{exc} A scene edit places native blocks only: importing a mesh file is not known to undo "
                             f"with the rest. Place it with place_generated_asset(asset_id='{asset_id}', scene_id=...), "
                             "then propose moves.") from exc
    return blocks


def _run_scene_edit(state: dict, document: dict, view: dict, blocks: dict) -> dict:
    """Carry out a preview in Rhino. The reply when it was not done holds ``message`` and ``document_changed``;
    when all of it is done there are only the placements' own warnings."""
    report_path = paths.exchange_dir() / f"scene_edit_{uuid.uuid4().hex}.txt"
    block_reports, placements = [], []
    for n, row in enumerate(view["script"]["placements"]):
        plan, contract = blocks[row["asset_id"]]
        block_reports.append(report_path.with_suffix(f".{n}.json"))
        placements.append({"instance_id": row["instance_id"], "name": f"Placement{n}", "source": clean_blocks.placement_class(
            f"Placement{n}", plan, x_mm=row["pose"]["x_mm"], y_mm=row["pose"]["y_mm"], z_mm=row["pose"]["z_mm"],
            rotation_degrees=row["pose"]["rotation_degrees"], layer="ALMOND-BLOCKS", report_path=str(block_reports[-1]),
            scene_cs=scene_document.placement_cs("new[] { id }", state["scene_id"], row, {}),
            **_clean_block_arguments(plan, contract))})
    script = scene_document.edit_script(state["scene_id"], document["document_key"], str(report_path),
                                        **{**view["script"], "placements": placements})
    def outcome() -> str:
        # The script writes its report last, so "done" decides: the reply can be lost although everything was done.
        try:
            return scene_document.parse_report(report_path.read_text(encoding="utf-8"))["outcome"]
        except (OSError, ValueError):
            return ""

    message, now = "Rhino did not say whether the edit was done.", None
    try:
        # The bridge gives a script 60 s unless asked for more; several new SubD blocks can take longer.
        reply = json.loads(_send_and_receive(
            json.dumps({"type": "execute", "script": script, "timeout_s": 110}).encode("utf-8"), timeout=125.0))
        if reply.get("status") != "success":
            message = f"Rhino could not do the edit: {reply.get('message')}"
    except (OSError, ValueError, AttributeError) as exc:
        message = f"Rhino could not be reached ({exc or type(exc).__name__})."
    try:
        if not outcome():
            # A script that is still running or waiting goes before this reading, so ask for its report again after it.
            now = _read_open_document(_linked_guids(state))
        if (result := outcome()) == "done":
            try:
                placed = [json.loads(path.read_text(encoding="utf-8")) for path in block_reports]
            except (OSError, ValueError):                   # only warnings are in there: the edit is done all the same
                placed = []
            return _fallback_warning(sum(int(r.get("subd_interpolation_fallbacks") or 0) for r in placed))
    except scene_document.DocumentUnavailable as exc:
        return {"document_changed": None, "message":
                f"{message} Whether the document changed is not known ({exc}). Look in Rhino, then call sync_scene."}
    finally:
        for path in (report_path, *block_reports):
            path.unlink(missing_ok=True)
    refusals = {
        "other_document": "Another document is open now. Open the scene's document and commit again.",
        "busy": "A Rhino command is running. Finish or cancel it, then commit again.",
        "no_undo": "Undo recording is off in this document, so the edit could not be taken back if it failed. Turn it on first.",
        "changed": "An edited item was changed a moment ago. Propose the edit again.",
    }
    if result in refusals:
        return {"message": refusals[result], "document_changed": False}
    if scene_document.same_content(document, now):
        return {"document_changed": False, "message": f"{message} Nothing was changed: the document reads as before."}
    return {"document_changed": True, "message": f"{message} The document is not as it was before: undoing the failed edit did "
            "not work completely, or someone changed it meanwhile. Check it in Rhino (Undo takes back the last step), then "
            "call sync_scene."}


@mcp.tool(annotations=READ_ONLY)
def propose_scene_edit(
    scene_id: Annotated[str, Field(description="Scene handle. Its document must be open in Rhino.")],
    edits: Annotated[list[scene_edit.SceneEdit], Field(description=(
        "Changes, in order, e.g. {action: move, instance_id, dx_mm: 300}, {action: move, instance_id, x_mm, y_mm, "
        "rotation_degrees}, {action: place, asset_id, x_mm, y_mm, room_id}, {action: remove, instance_id}, "
        "{action: assign, instance_id, room_id, locked}."), min_length=1, max_length=scene_edit.MAX_EDITS)],
    allow_locked: Annotated[bool, Field(description="Accept edits of items marked as locked. Ask the user first.")] = False,
) -> dict:
    """
    Plans furniture moves, placements and removals in a scene and shows the result before anything changes in Rhino.
    Returns a proposal_id for commit_scene_edit, each item's pose after the edit, and the collisions and
    outside-room items the layout would then have, with "new" marking those it does not have now (bounding
    boxes, rooms as boxes). Use it instead of a script to rearrange a scene; get_design_scene(list_items=true) gives
    the instance ids. Items are read from the open document as they stand now.
    """
    try:
        edits = scene_edit.read_edits(edits)
        state, document = _editable_scene(scene_id.strip())
        _placeable(edits)
        view = _preview_edits(state, document, edits)
        if view["locked"] and not allow_locked:
            return {"status": "error", "locked_items": view["locked"],
                    "message": "These items are locked in the scene, so nothing was proposed. Leave them out, or ask the user "
                               "and pass allow_locked=true."}
        proposal_id, expires = retrieval_store.save_proposal(state["scene_id"], {
            "edits": edits, "document_key": document["document_key"], "document_name": document["name"],
            "edited": view["edited"], "check": view["check"]})
        check = scene_edit.check_report(view["check"])
        unsaved = _sync_report(view["before"], 1)["difference_counts"]
        return {
            "status": "success", "proposal_id": proposal_id, "expires": expires, "document": document["name"],
            "items": view["items"], **check,
            **({"locked_items": view["locked"]} if view["locked"] else {}),
            **({"unsynced_changes": unsaved} if unsaved else {}), **({"notes": view["after"]["notes"]} if view["after"]["notes"] else {}),
            "next_step": "Nothing has changed yet. commit_scene_edit(proposal_id) does all of it"
                         + (", with allow_new_collisions=true if the user accepts the new collisions." if check["new_collision_count"]
                            else "."),
        }
    except (scene_document.DocumentUnavailable, ValueError) as exc:
        return {"status": "error", "message": str(exc)}


@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": True, "openWorldHint": False})
def commit_scene_edit(
    proposal_id: Annotated[str, Field(description="From propose_scene_edit.")],
    allow_new_collisions: Annotated[bool, Field(description=(
        "Go ahead although the edit makes items collide that do not collide now. Ask the user first."))] = False,
) -> dict:
    """
    Carries out a proposed scene edit in Rhino as one undo step, or changes nothing at all.
    Reads the open document again first and refuses when another document is open, an edited item has changed, or
    the collision and room check gives another result than in the proposal. A failure in Rhino takes back what was already done.
    document_changed and ledger_changed say what happened. After an Undo in Rhino, call sync_scene.
    """
    unchanged = {"status": "error", "document_changed": False, "ledger_changed": False}
    try:
        proposal = retrieval_store.get_proposal(proposal_id.strip())
        if not proposal:
            return {**unchanged, "message": f"Unknown or expired proposal_id: {proposal_id}. Propose the edit again."}
        if proposal["committed_at"]:
            return {**unchanged, "message": f"This proposal was already carried out ({proposal['committed_at']})."}
        state, document = _editable_scene(proposal["scene_id"])
        if document["document_key"] != proposal["document_key"]:
            return {**unchanged, "message": f"The proposal was made for {proposal['document_name']}, but {document['name']} is open now "
                                            "(or it was saved under another name). Open that document, or propose again."}
        view = _preview_edits(state, document, proposal["edits"])
        if changed := scene_edit.changed_items(proposal["edited"], view["edited"]):
            return {**unchanged, "changed_items": changed,
                    "message": "These items changed since the proposal. Propose the edit again."}
        check = scene_edit.check_report(view["check"])
        if view["check"] != proposal["check"]:
            return {**unchanged, **check, "message": "The scene changed since the proposal, so its collisions or outside-room items "
                                                     "are now other ones. Propose the edit again."}
        if check["new_collision_count"] and not allow_new_collisions:
            return {**unchanged, **check, "message": "The edit makes new collisions. Change it, or ask the user and pass "
                                                     "allow_new_collisions=true."}
        done = _run_scene_edit(state, document, view, _placeable(proposal["edits"]))
    except (scene_document.DocumentUnavailable, ValueError) as exc:
        return {**unchanged, "message": str(exc)}
    if "message" in done:
        return {"status": "error", "ledger_changed": False, **done}

    try:
        retrieval_store.proposal_committed(proposal_id.strip())
        state = retrieval_store.scene_state(proposal["scene_id"])
        # The ledger takes what stands in Rhino now, not what was planned.
        plan = scene_document.plan_sync(state, _read_open_document(_linked_guids(state)), retrieval_store.get_asset, view["decided"])
        plan["origin"] = {"proposal_id": proposal_id.strip(), "edits": proposal["edits"]}
        revision = retrieval_store.apply_document_plan(plan)
        now = retrieval_store.validate_scene(proposal["scene_id"], limit=None)
    except (scene_document.DocumentUnavailable, ValueError, KeyError, sqlite3.Error) as exc:
        return {"status": "error", "document_changed": True, "ledger_changed": False, "message":
                f"The edit is done in Rhino, but the ledger could not be updated ({exc}). Call sync_scene; do not commit again."}
    return {
        "status": "success", "document_changed": True, "ledger_changed": True, "revision": revision, "document": document["name"],
        "items": scene_edit.items(view["actions"], view["before"], plan),
        **scene_edit.check_report(scene_edit.compare_checks(view["check_before"], now)),
        **done, "undo": "One Undo in Rhino takes the whole edit back; call sync_scene after it.",
    }


def _scene_inventory(guids: list[str]) -> dict:
    ids = scene_audit.object_ids(guids)
    reply = json.loads(_send_and_receive(json.dumps({'type':'scene_inventory','guids':ids}).encode('utf-8')))
    if not isinstance(reply, dict) or reply.get('status') != 'ok':
        message = reply.get('message', 'Unexpected scene inventory reply') if isinstance(reply, dict) else 'Unexpected reply'
        raise ValueError(message + ' (Scene auditing needs a matching development almondbridge.)')
    scene_audit.validate_inventory(reply)
    if set(reply['requested_ids']) != set(ids):
        raise ValueError('Bridge inventory did not match the requested object IDs')
    return reply


@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False})
def capture_scene_metadata_snapshot(
    name: Annotated[str, Field(description="Name of the baseline, 1-200 characters.")],
    guids: Annotated[list[str], Field(description="The 1-500 Rhino objects to record.")],
) -> dict:
    """Explicitly record 1-500 Rhino objects as an immutable local baseline.

    Reads hidden/locked objects too. Stores bounds and quantities in mm, Almond
    user text, block transforms and geometry CRCs. Writes only a new local DB
    record; geometry and existing snapshots are unchanged. Keep snapshot_id for
    audit_scene_metadata. Requires the matching development bridge.
    """
    try:
        inventory = _scene_inventory(guids)
        return {'status':'success','snapshot':retrieval_store.capture_metadata_snapshot(name,inventory),
                'scope':'Explicit objects only. Capture records current state, not verified metadata truth.'}
    except (ValueError, OSError, KeyError) as exc:
        return {'status':'error','message':str(exc)}


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def audit_scene_metadata(
    snapshot_id: Annotated[str, Field(description="Baseline from capture_scene_metadata_snapshot.")],
    absolute_mm: Annotated[float, Field(description="Length difference still treated as unchanged.")] = 0.1,
    relative: Annotated[float, Field(description="Difference relative to object size still treated as unchanged.")] = 1e-6,
    detail_limit: Annotated[int, Field(description="Most changed objects to list (1-500); counts are always complete.")] = 100,
) -> dict:
    """Read-only comparison of the current Rhino document with a recorded snapshot.

    Reports deleted/moved/resized objects, block transforms/definition changes,
    changed Almond user text and geometric quantities. Tags the scene ledger
    adds later are not reported as changes. Never refreshes the baseline, repairs metadata, selects objects or changes their appearance.
    A unit conversion is compared physically in mm; native CRC/linear transform
    checks are skipped across different unit systems and reported as limited
    coverage. A different document is an error, not a deletion verdict.
    """
    try:
        snapshot = retrieval_store.get_metadata_snapshot(snapshot_id)
        if snapshot is None:
            raise ValueError('Unknown metadata snapshot_id')
        baseline = snapshot['inventory']
        inventory = _scene_inventory(baseline['requested_ids'])
        report = scene_audit.compare(baseline,inventory,absolute_mm,relative,detail_limit)
        return {**report,'snapshot_id':snapshot_id,'baseline_created_at':snapshot['created_at'],
                'document_key':inventory['document_key']}
    except (ValueError, OSError, KeyError) as exc:
        return {'status':'error','message':str(exc)}


@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False})
def show_scene_metadata_issues(
    snapshot_id: Annotated[str, Field(description="Baseline to audit and show; not needed with clear.")] = "",
    clear: Annotated[bool, Field(description="Remove the boxes instead of showing them.")] = False,
) -> dict:
    """Show temporary warning boxes/labels for a fresh audit, or clear them.

    Does not bake geometry, change attributes, alter selection or repair data.
    Missing objects get a box at their recorded position. Requires the matching
    development bridge; call with clear=True when finished reviewing.
    """
    try:
        request = {'type':'scene_audit_overlay','clear':clear}
        if not clear:
            report = audit_scene_metadata(snapshot_id,detail_limit=scene_audit.MAX_OBJECTS)
            if report['status'] != 'success':
                return report
            request.update(document_key=report['document_key'],issues=report['issues'])
        reply = json.loads(_send_and_receive(json.dumps(request).encode('utf-8')))
        if not isinstance(reply, dict):
            raise ValueError('Unexpected overlay reply')
        return reply
    except (ValueError, OSError, KeyError) as exc:
        return {'status':'error','message':str(exc)}


def _dimension_check(asset: dict, bounds: dict | None, scale: float) -> dict | None:
    """Flags gross mismatches between placed AABB and catalogue dimensions.

    Sorted-extent comparison so plan rotations don't false-positive. Only
    returns a payload on failure; a clean placement stays silent.
    """
    dims = asset.get("dimensions_mm") or {}
    expected = [dims.get("width"), dims.get("depth"), dims.get("height")]
    if not bounds or not all(isinstance(v, (int, float)) and v > 0 for v in expected):
        return None
    try:
        placed = sorted(
            abs(float(bounds["max"][i]) - float(bounds["min"][i])) for i in range(3)
        )
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    expected_sorted = sorted(float(v) * scale for v in expected)
    tolerance = 0.15
    mismatched = [
        axis for axis, (p, e) in enumerate(zip(placed, expected_sorted))
        if e > 0 and abs(p - e) / e > tolerance
    ]
    if not mismatched:
        return None
    return {
        "status": "mismatch",
        "expected_sorted_mm": [round(v, 1) for v in expected_sorted],
        "placed_sorted_mm": [round(v, 1) for v in placed],
        "tolerance": tolerance,
        "note": "Placed geometry deviates from catalogue dimensions beyond "
                "tolerance; inspect the source model (see manifest match note).",
    }


def _apply_import_correction(object_guid: str, rotate_x_degrees: float, target_z: float) -> bool:
    """Re-orients a placed instance whose source geometry is mis-oriented
    (manifest import_correction), then re-seats it on the placement plane."""
    script = f"""
using System;
using System.Collections.Generic;
using Rhino;
using Rhino.Geometry;

public class Script
{{
    public static List<Guid> Run(RhinoDoc doc)
    {{
        var id = new Guid("{object_guid}");
        var obj = doc.Objects.FindId(id);
        if (obj == null) return new List<Guid>();
        var bb = obj.Geometry.GetBoundingBox(true);
        var rot = Transform.Rotation(RhinoMath.ToRadians({rotate_x_degrees}), Vector3d.XAxis, bb.Center);
        doc.Objects.Transform(id, rot, true);
        var obj2 = doc.Objects.FindId(id);
        if (obj2 != null)
        {{
            var bb2 = obj2.Geometry.GetBoundingBox(true);
            doc.Objects.Transform(id, Transform.Translation(0, 0, {target_z} - bb2.Min.Z), true);
        }}
        doc.Views.Redraw();
        return new List<Guid>();
    }}
}}
"""
    payload = json.dumps({"type": "execute", "script": script}).encode("utf-8")
    try:
        response = json.loads(_send_and_receive(payload, timeout=30.0))
        return response.get("status") == "success"
    except Exception:
        return False


def _material_script(material: dict, guid_list: list[str],
                     apply_render_material: bool, attach_metadata: bool,
                     extra_strings: dict[str, str] | None = None) -> str:
    """C# for the bridge: create/reuse a PBR doc material, assign it to the
    objects, and write almond:* user strings (Datasmith metadata in Unreal)."""
    r, g, b = (int(v) for v in material["base_color"])
    metallic = float(material["metallic"])
    roughness = float(material["roughness"])
    opacity = float(material["opacity"])
    mat_name = "ALMOND::" + material["material_id"]
    guid_array = ", ".join(f'"{value}"' for value in guid_list)
    user_strings = {
        "almond:material_id": material["material_id"],
        "almond:material_name": material["name"],
        "almond:material_category": material["category"],
        "almond:ue_material_slot": material["ue_material_slot"],
        "almond:base_color": f"{r},{g},{b}",
        "almond:metallic": f"{metallic:g}",
        "almond:roughness": f"{roughness:g}",
        "almond:opacity": f"{opacity:g}",
    }
    if extra_strings:
        user_strings.update(extra_strings)
    set_strings = "\n                ".join(
        f'obj.Attributes.SetUserString("{key}", "{value.replace(chr(34), "")}");'
        for key, value in user_strings.items()
    ) if attach_metadata else "// metadata disabled"
    assign_material = """
                var att = obj.Attributes;
                att.MaterialIndex = matIndex;
                att.MaterialSource = Rhino.DocObjects.ObjectMaterialSource.MaterialFromObject;
""" if apply_render_material else "\n                // render material disabled\n"
    return f"""
using System;
using System.Collections.Generic;
using Rhino;

public class Script
{{
    public static List<Guid> Run(RhinoDoc doc)
    {{
        int matIndex = -1;
        string matName = "{mat_name}";
        for (int i = 0; i < doc.Materials.Count; i++)
        {{
            var existing = doc.Materials[i];
            if (existing != null && !existing.IsDeleted && existing.Name == matName)
            {{ matIndex = i; break; }}
        }}
        if (matIndex < 0)
        {{
            var mat = new Rhino.DocObjects.Material();
            mat.Name = matName;
            mat.DiffuseColor = System.Drawing.Color.FromArgb({r}, {g}, {b});
            mat.Transparency = {1.0 - opacity:g};
            mat.ToPhysicallyBased();
            var pb = mat.PhysicallyBased;
            if (pb != null)
            {{
                pb.BaseColor = new Rhino.Display.Color4f({r}f / 255f, {g}f / 255f, {b}f / 255f, 1f);
                pb.Metallic = {metallic:g};
                pb.Roughness = {roughness:g};
                pb.Opacity = {opacity:g};
            }}
            matIndex = doc.Materials.Add(mat);
        }}

        var done = new List<Guid>();
        foreach (string s in new[] {{ {guid_array} }})
        {{
            var obj = doc.Objects.FindId(new Guid(s));
            if (obj == null) continue;{assign_material}                {set_strings}
            obj.CommitChanges();
            done.Add(obj.Id);
        }}
        doc.Views.Redraw();
        RhinoApp.WriteLine("Almond material '" + matName + "' applied to " + done.Count + " object(s).");
        return done;
    }}
}}
"""


@mcp.tool(annotations=READ_ONLY)
def list_materials(category: str = "", query: str = "") -> str:
    """
    Lists the curated PBR material library used by assign_material.

    Each entry carries metallic/roughness PBR channels, an Unreal material
    slot name (ue_material_slot) for deterministic remapping after import,
    and tags. Categories: metal, plastic, glass, wood, mineral, polymer.
    """
    materials = material_library.list(category=category, query=query)
    return json.dumps({
        "total": len(materials),
        "materials": materials,
        "library_dir": str(material_library.directory),
    })


@mcp.tool(annotations=READ_ONLY)
def get_construction_guidance(
    query: str = "",
    category: str = "",
    material: str = "",
    structure_type: str = "",
    span_m: float = 0.0,
    include_reference_data: bool = False,
) -> str:
    """
    Curated construction-system guidance for generating structures that are
    built the way real buildings are built - not arbitrary members in space.
    Parameters are distilled from Ching's Building Construction Illustrated
    (4th ed.): per-system span ranges, depth rules of thumb (depth = span/N),
    member spacing, element roles, and assembly notes.

    Call this BEFORE generating structural geometry: pick a system, size and
    space members from its rules, then generate and run validate_structure
    (which cross-checks the result against this same library). Each system
    names its structural_material (validate_structure vocabulary) and
    render_material_ids (assign_material vocabulary), so the declared
    construction material flows through analysis AND appears on the Rhino
    objects.

    Args:
        query: Free-text filter (e.g. "glulam", "longspan", "bearing wall").
        category: "floor", "wall", "roof", "foundation" (empty = all).
        material: "Wood", "Steel", "Concrete" - validate_structure names.
        structure_type: validate_structure type ("beam", "truss", "shell",
            "frame", "canopy", "gridshell", "membrane", "highrise").
        span_m: If > 0, each returned system reports fits_span and
            suggested member depths from its span-ratio rules.
        include_reference_data: Also return occupancy live loads (kPa) and
            material densities (kg/m3) for choosing load_kn inputs.
    Returns:
        JSON: {total, systems: [...], reference?} - for wall systems
        span_range_m is the unsupported height range (span_axis "vertical").
    """
    systems = construction_library.list(
        category=category, query=query, material=material,
        structure_type=structure_type)
    payload: dict = {
        "total": len(systems),
        "source": construction_library.source,
        "systems": [],
    }
    for system in systems:
        card = dict(system)
        if span_m > 0:
            lo, hi = system["span_range_m"]
            if hi > 0:
                card["fits_span"] = bool(lo <= span_m <= hi)
                depths = [
                    {"element": rule["element"],
                     "suggested_depth_mm": round(span_m * 1000 / rule["span_ratio"]),
                     "rule": f"span/{rule['span_ratio']}"}
                    for rule in system.get("depth_rules", [])
                    if rule.get("span_ratio")
                ]
                if depths:
                    card["depth_guidance"] = depths
        payload["systems"].append(card)
    if any("depth_guidance" in card for card in payload["systems"]):
        payload["depth_guidance_basis"] = ("Heuristic: span/depth rules of thumb from the source above, for a first "
                                           "size. Check the members with validate_structure.")
    if include_reference_data:
        payload["reference"] = construction_library.reference
    if not systems:
        payload["hint"] = ("No system matched. Loosen the filters, or call "
                          "with no arguments to list all systems.")
    return json.dumps(payload)


@mcp.tool(annotations=READ_ONLY)
def get_typology_narrative(
    query: str = "",
    construction_system: str = "",
    structure_type: str = "",
    limit: int = 5,
) -> str:
    """
    Architectural typology narratives for project storytelling - precedents,
    eras, and urban roles distilled from Ching, Jarzombek & Prakash's
    A Global History of Architecture, with page references (gha_ref).

    NARRATION ONLY: use these entries to caption, contextualize and narrate
    a design (which tradition a courtyard block belongs to, what a truss
    hall's civic ancestors are). They must NEVER drive geometry, member
    sizing, or structural decisions - that is get_construction_guidance's
    job. A natural pairing: after building with a construction system, call
    this with construction_system=<that system_id> to fetch the lineage for
    the project description.

    Args:
        query: Free text (e.g. "courtyard", "skyscraper", "timber hall").
        construction_system: Filter to entries related to a construction
            library system_id (e.g. "steel-column-frame").
        structure_type: Filter by validate_structure type ("shell",
            "truss", "frame", "membrane", ...).
        limit: Maximum entries returned (default 5).
    Returns:
        JSON: {total, entries: [{typology_id, name, era, region, narrative,
        precedents, related_construction_systems, urban_role, gha_ref,
        tags}], source}.
    """
    entries = history_library.list(query=query,
                                   construction_system=construction_system,
                                   structure_type=structure_type)
    return json.dumps({
        "total": len(entries),
        "entries": entries[:max(1, limit)],
        "source": history_library.source,
    })


@mcp.tool(annotations=READ_ONLY)
def check_egress(
    plate_bounds_mm: list[float],
    exits: list[dict],
    occupancy: str = "business",
    stories: int = 1,
    sprinklered: bool = True,
    net_area_m2: float = 0.0,
    travel_distances_m: list[float] = [],
    dead_end_m: float = 0.0,
) -> str:
    """
    Checks a floor plate's means of egress against the construction library's
    egress rules (BCI A.10-A.13 framework + IBC-typical numeric factors -
    always verify against the governing code; the response repeats this).

    Call AFTER laying out cores/exits and BEFORE detailing: it verifies exit
    count, exit separation, egress width, travel distances and dead ends in
    one pass, and names the failing requirement so the layout can be fixed
    (add an exit, move a core, widen a stair) instead of guessed at.

    Args:
        plate_bounds_mm: Floor plate [min_x, min_y, max_x, max_y] in mm
            (sets gross area and the diagonal used for exit separation).
        exits: One entry per exit (stair door or exterior exit door):
            {"name": str, "x_mm": float, "y_mm": float, "width_mm": float}.
            Positions are the door centers; width is the clear egress width.
        occupancy: Occupant-load key: business, mercantile, assembly_
            unconcentrated, classroom, residential, storage.
        stories: Stories served. Above 1, at least two exits are required
            and exit width demand uses the stair factor (7.6 mm/occupant)
            instead of the door factor (5.1).
        sprinklered: Sprinklered throughout (affects separation fraction,
            travel-distance and dead-end limits).
        net_area_m2: Override the occupied area; 0 uses the gross plate area.
        travel_distances_m: Measured worst-case travel distances (e.g. from
            drawn egress paths); empty skips the travel check.
        dead_end_m: Longest dead-end corridor in metres; 0 skips the check.
    Returns:
        JSON: {passed, occupant_load, checks: [{check, required, provided,
        passed, basis}], warnings, source_note}.
    """
    rules = construction_library.reference.get("egress_rules")
    if not rules:
        return json.dumps({"status": "error",
                           "message": "egress_rules missing from the construction manifest."})
    if len(plate_bounds_mm) != 4:
        return json.dumps({"status": "error",
                           "message": "plate_bounds_mm must be [min_x, min_y, max_x, max_y]."})
    if not exits:
        return json.dumps({"status": "error", "message": "exits must not be empty."})

    import math as _math
    x0, y0, x1, y1 = plate_bounds_mm
    width_m, depth_m = abs(x1 - x0) / 1000, abs(y1 - y0) / 1000
    gross_m2 = width_m * depth_m
    area_m2 = net_area_m2 if net_area_m2 > 0 else gross_m2
    diagonal_m = _math.hypot(width_m, depth_m)

    factors = rules["occupant_load_m2_per_person"]
    if occupancy not in factors:
        return json.dumps({"status": "error",
                           "message": f"Unknown occupancy '{occupancy}'. "
                                      f"Known: {', '.join(sorted(factors))}"})
    occupant_load = _math.ceil(area_m2 / factors[occupancy])

    checks, warnings = [], []

    def add(check, required, provided, passed, basis):
        checks.append({"check": check, "required": required,
                       "provided": provided, "passed": bool(passed), "basis": basis})

    # 1. number of exits
    exits_required = 4
    for tier in rules["exits_required_by_occupant_load"]:
        cap = tier["max_occupants"]
        if cap is None or occupant_load <= cap:
            exits_required = tier["exits"]
            break
    if stories > 1:
        exits_required = max(exits_required, 2)
    add("exit_count", exits_required, len(exits), len(exits) >= exits_required,
        "occupant-load tiers; multi-story business needs two (IBC-typical)")

    # 2. exit separation (straight line between the two most remote exits)
    frac = rules["exit_separation_fraction_of_diagonal"][
        "sprinklered" if sprinklered else "unsprinklered"]
    sep_req_m = diagonal_m * frac
    sep_m = 0.0
    for i in range(len(exits)):
        for j in range(i + 1, len(exits)):
            d = _math.hypot(exits[i]["x_mm"] - exits[j]["x_mm"],
                            exits[i]["y_mm"] - exits[j]["y_mm"]) / 1000
            sep_m = max(sep_m, d)
    if len(exits) >= 2:
        add("exit_separation_m", round(sep_req_m, 2), round(sep_m, 2),
            sep_m >= sep_req_m,
            f"diagonal {diagonal_m:.1f} m x {frac:g} ({'sprinklered' if sprinklered else 'unsprinklered'})")

    # 3. egress width: total, and per-exit minimum
    per_occ = rules["egress_width_mm_per_occupant"][
        "stairs" if stories > 1 else "doors_corridors"]
    total_req = occupant_load * per_occ
    total_prov = sum(float(e.get("width_mm", 0)) for e in exits)
    add("total_egress_width_mm", round(total_req), round(total_prov),
        total_prov >= total_req,
        f"{occupant_load} occupants x {per_occ} mm ({'stair' if stories > 1 else 'door'} factor)")
    min_w = (rules["min_widths_mm"]["exit_stair"] if occupant_load >= 50
             else rules["min_widths_mm"]["stair_serving_under_50"]) if stories > 1 \
        else rules["min_widths_mm"]["door_clear"]
    narrow = [e.get("name", "?") for e in exits if float(e.get("width_mm", 0)) < min_w]
    add("min_exit_width_mm", min_w,
        min(float(e.get("width_mm", 0)) for e in exits),
        not narrow, "BCI 9.04 stair width" if stories > 1 else "door clear width")
    if narrow:
        warnings.append(f"Exits below minimum width: {', '.join(narrow)}.")

    # 4. travel distance
    if travel_distances_m:
        limit = rules["max_travel_distance_m"][
            "business_sprinklered" if sprinklered else "business_unsprinklered"]
        worst = max(travel_distances_m)
        basis = "business limits (IBC-typical)"
        if occupancy != "business":
            basis += f"; no {occupancy}-specific limit in the library - verify"
            warnings.append(f"Travel-distance limit uses business values for "
                            f"'{occupancy}' occupancy; verify the governing code.")
        add("max_travel_distance_m", limit, round(worst, 1), worst <= limit, basis)

    # 5. dead-end corridor
    if dead_end_m > 0:
        limit = rules["max_dead_end_corridor_m"][
            "sprinklered_business" if sprinklered else "default"]
        add("max_dead_end_m", limit, round(dead_end_m, 1), dead_end_m <= limit,
            "sprinklered" if sprinklered else "unsprinklered default")

    return json.dumps({
        "passed": all(c["passed"] for c in checks),
        "occupancy": occupancy,
        "occupant_load": occupant_load,
        "area_m2": round(area_m2, 1),
        "gross_area_m2": round(gross_m2, 1),
        "checks": checks,
        "warnings": warnings,
        "source_note": rules.get("source_note", ""),
    })


@mcp.tool()
def assign_material(
    guids: list[str],
    material_id: str,
    apply_render_material: bool = True,
    attach_metadata: bool = True,
    structural_role: str = "",
    construction_system: str = "",
) -> str:
    """
    Assigns a curated PBR material to Rhino objects and stamps them with
    machine-readable material metadata for downstream pipelines (Unreal).

    For structural members, also declare what the object IS in construction
    terms: structural_role (e.g. "joist", "girder", "stud", "truss_chord")
    and construction_system (a system_id from get_construction_guidance).
    These are written as almond:structural_role / almond:construction_system
    user text on the objects, so the stated construction intent lives on the
    Rhino geometry itself and survives export. If the chosen material_id is
    not a typical finish for the declared system, the response carries a
    warning (it still applies).

    Two effects, independently switchable:
    - apply_render_material: creates/reuses a physically-based Rhino
      material (ALMOND::<material_id>) and assigns it per object, so GLB
      export (publish_to_chestnut) and Datasmith carry real PBR channels.
    - attach_metadata: writes almond:* user-text keys (material_id, name,
      category, ue_material_slot, base_color, metallic, roughness, opacity)
      on each object - Datasmith imports these as asset metadata in Unreal,
      so materials can be remapped by ue_material_slot deterministically.

    Works on breps, meshes, and block instances (an instance's material
    applies to definition geometry set to 'by parent'; the metadata is
    always attached to the instance itself). Call list_materials first to
    discover material_ids.
    """
    material = material_library.get(material_id)
    if not material:
        known = ", ".join(sorted(material_library.materials)) or "none loaded"
        return json.dumps({
            "status": "error",
            "message": f"Unknown material_id: {material_id}. Known: {known}",
        })
    guid_list = []
    for value in guids:
        try:
            guid_list.append(str(uuid.UUID(str(value))))
        except ValueError:
            return json.dumps({
                "status": "error",
                "message": f"Invalid Rhino object GUID: {value}",
            })
    if not guid_list:
        return json.dumps({"status": "error", "message": "guids must not be empty."})

    warnings = []
    extra_strings: dict[str, str] = {}
    if structural_role:
        extra_strings["almond:structural_role"] = structural_role
    if construction_system:
        system = construction_library.get(construction_system)
        if system is None:
            known = ", ".join(sorted(construction_library.systems)) or "none loaded"
            return json.dumps({
                "status": "error",
                "message": f"Unknown construction_system: {construction_system}. "
                           f"Known: {known}",
            })
        extra_strings["almond:construction_system"] = construction_system
        extra_strings["almond:structural_material"] = system["structural_material"]
        typical = system.get("render_material_ids", [])
        if typical and material_id not in typical:
            warnings.append(
                f"Material '{material_id}' is not a typical finish for "
                f"{construction_system} (typical: {', '.join(typical)}). "
                f"Applied anyway.")

    script = _material_script(material, guid_list, apply_render_material,
                              attach_metadata, extra_strings)
    payload = json.dumps({"type": "execute", "script": script}).encode("utf-8")
    try:
        response = json.loads(_send_and_receive(payload, timeout=60.0))
    except ConnectionRefusedError:
        return json.dumps({"status": "error", "message": "Rhino bridge is unavailable. Start RhinoAlmondBridge first."})
    except Exception as exc:
        return json.dumps({"status": "error", "message": f"Material assignment failed: {exc}"})
    if response.get("status") != "success":
        return json.dumps(response)
    applied = response.get("guids") or []
    result = {
        "status": "success",
        "material_id": material_id,
        "rhino_material_name": "ALMOND::" + material_id,
        "ue_material_slot": material["ue_material_slot"],
        "applied_count": len(applied),
        "requested_count": len(guid_list),
        "applied_guids": applied,
        "metadata_attached": attach_metadata,
        "render_material_applied": apply_render_material,
    }
    if structural_role:
        result["structural_role"] = structural_role
    if construction_system:
        result["construction_system"] = construction_system
    if warnings:
        result["warnings"] = warnings
    return json.dumps(result)


@mcp.tool()
def place_drawing_asset(
    asset_id: Annotated[str, Field(description="From search_drawing_assets")],
    x: Annotated[float, Field(description="Insertion point, in the document's units")] = 0,
    y: Annotated[float, Field(description="As x")] = 0,
    z: Annotated[float, Field(description="As x")] = 0,
    rotation_degrees: Annotated[float, Field(description="About world Z")] = 0,
    scale: Annotated[float, Field(description="Above 0, at most 100")] = 1,
) -> str:
    """
    Places a drawing or diagram asset (SKP, SVG, DWG, DXF, 3DM) as a reusable Rhino block on
    ALMOND-DRAW::ASSETS, apart from the library's model blocks. Only files listed in Almond's own
    manifests are accepted. For furniture use place_generated_asset or place_clean_block.
    """
    return _place_drawing_asset(asset_id, x, y, z, rotation_degrees, scale)


def _place_drawing_asset(asset_id: str, x: float, y: float, z: float, rotation_degrees: float, scale: float,
                         library: str = "") -> str:
    asset = _drawing_asset(asset_id, library)
    if not asset:
        return json.dumps({
            "status": "error",
            "message": f"Unknown {library or 'drawing'} asset_id: {asset_id}",
        })
    if not asset.get("file_available"):
        return json.dumps({
            "status": "error",
            "message": f"Drawing asset file is missing for {asset_id}.",
        })
    numeric_values = [x, y, z, rotation_degrees, scale]
    if not all(
        isinstance(value, (int, float))
        and abs(value) != float("inf")
        and value == value
        for value in numeric_values
    ):
        return json.dumps({
            "status": "error",
            "message": "Placement values must be finite numbers.",
        })
    if scale <= 0 or scale > 100:
        return json.dumps({
            "status": "error",
            "message": "scale must be greater than 0 and no more than 100.",
        })

    payload = json.dumps({
        "type": "place_drawing_asset",
        "asset_id": asset_id,
        "file_path": asset["_resolved_file"],
        "name": f"{asset.get('product', '')} {asset.get('variant', '')}".strip(),
        "position": [x, y, z],
        "rotation_degrees": rotation_degrees,
        "scale": scale,
        "metadata": {
            "library_id": asset["library_id"],
            "product": asset.get("product"),
            "variant": asset.get("variant"),
            "category": asset.get("category"),
            "dimensions_mm": asset.get("dimensions_mm"),
            "drawing_roles": asset.get("drawing_roles", []),
            "lod": asset.get("lod"),
            "warehouse_url": asset.get("warehouse_url"),
            "match_status": asset.get("match_status"),
        },
    }).encode("utf-8")

    try:
        return _send_and_receive(payload, timeout=90.0)
    except socket.timeout:
        return json.dumps({"status": "error", "message": "Rhino drawing-asset import timed out."})
    except ConnectionRefusedError:
        return json.dumps({
            "status": "error",
            "message": "Rhino bridge is unavailable. Start RhinoAlmondBridge first.",
        })
    except Exception as exc:
        return json.dumps({
            "status": "error",
            "message": f"Drawing asset placement failed: {exc}",
        })


def _apply_recipe_extras(recipe: dict, reply: dict) -> None:
    """Make the recipe's linetypes and hatches in Rhino and record the outcome in *reply*."""
    report = Path(tempfile.gettempdir()) / f"almond_style_{uuid.uuid4().hex}.txt"
    try:
        script = drawing_style.extras_script(recipe, report)
        if script is None:
            return
        result = json.loads(_send_and_receive(json.dumps({"type": "execute", "script": script}).encode("utf-8"), timeout=60.0))
        if not report.is_file():
            raise RuntimeError(result.get("message") or "no report from Rhino")
        status, _, detail = report.read_text(encoding="utf-8").partition("|")
        if status != "ok":
            raise RuntimeError(detail)
        linetypes = recipe.get("linetypes") or {}
        for layer, wanted in zip(reply.get("layers", []), recipe.get("layers", [])):
            if wanted.get("linetype") in linetypes:
                layer["linetype"] = wanted["linetype"]
        reply["hatch_patterns"] = int(detail)
    except Exception as exc:
        reply["warning"] = f"The layers are ready, but their linetypes and hatches are not: {exc}"
    finally:
        report.unlink(missing_ok=True)


@mcp.tool()
def apply_drawing_style(recipe_id: str = "technical_axon_v1") -> str:
    """
    Creates or updates the Rhino layer hierarchy, plot weights, colours,
    linetypes and hatch patterns defined by an audited drawing recipe.

    light_section_v1 suits sections and section perspectives: light pens and
    solid black only in the cut. Read its style_rules and each layer's "use"
    with get_drawing_recipe before drawing. Recipes share ALMOND-DRAW layers,
    so applying one restyles what another recipe drew.
    """
    recipe = drawing_recipe_indexer.get(recipe_id)
    if not recipe:
        return json.dumps({
            "status": "error",
            "message": f"Unknown drawing recipe_id: {recipe_id}",
        })
    payload = json.dumps({
        "type": "apply_drawing_style",
        "recipe_id": recipe_id,
        "layers": drawing_style.bridge_layers(recipe),
    }).encode("utf-8")
    try:
        reply = json.loads(_send_and_receive(payload, timeout=60.0))
        if reply.get("status") == "success":
            _apply_recipe_extras(recipe, reply)
        return json.dumps(reply)
    except socket.timeout:
        return json.dumps({"status": "error", "message": "Applying drawing style timed out."})
    except ConnectionRefusedError:
        return json.dumps({
            "status": "error",
            "message": "Rhino bridge is unavailable. Start RhinoAlmondBridge first.",
        })
    except Exception as exc:
        return json.dumps({
            "status": "error",
            "message": f"Drawing style application failed: {exc}",
        })


@mcp.tool()
def import_drawing_hatch_patterns(asset_id: str) -> str:
    """
    Imports the AutoCAD-style .pat hatch definitions of an indexed drawing
    asset into the active Rhino document's hatch pattern table.

    The tool accepts only .pat files resolved from the controlled
    DrawingAssetfiles manifest, mirroring the placement tools' security
    boundary.
    """
    asset = drawing_asset_indexer.get(asset_id)
    if not asset:
        return json.dumps({
            "status": "error",
            "message": f"Unknown drawing asset_id: {asset_id}",
        })
    if not asset.get("file_available"):
        return json.dumps({
            "status": "error",
            "message": f"Drawing asset file is missing for {asset_id}.",
        })
    resolved = asset["_resolved_file"]
    if not resolved.lower().endswith(".pat"):
        return json.dumps({
            "status": "error",
            "message": f"Asset {asset_id} is not a .pat hatch definition file.",
        })
    payload = json.dumps({
        "type": "import_hatch_patterns",
        "file_path": resolved,
    }).encode("utf-8")
    try:
        return _send_and_receive(payload, timeout=60.0)
    except socket.timeout:
        return json.dumps({"status": "error", "message": "Hatch pattern import timed out."})
    except ConnectionRefusedError:
        return json.dumps({
            "status": "error",
            "message": "Rhino bridge is unavailable. Start RhinoAlmondBridge first.",
        })
    except Exception as exc:
        return json.dumps({
            "status": "error",
            "message": f"Hatch pattern import failed: {exc}",
        })


@mcp.tool()
def execute_rhino_script(script: str) -> str:
    """
    Sends a C# RhinoCommon script to the Rhino 3D Bridge for compilation and execution.
    The script is compiled by Roslyn inside Rhino and executed natively as JIT-compiled C#.

    The script MUST define a class with a static Run method that returns created GUIDs:

        public class Script
        {
            public static List<Guid> Run(RhinoDoc doc)
            {
                var guids = new List<Guid>();
                // Use doc.Objects.AddSphere(), doc.Objects.AddBrep(), etc.
                // Append each GUID: guids.Add(guid);
                return guids;
            }
        }

    Available namespaces (auto-imported if not present):
        System, System.Collections.Generic, System.Linq,
        Rhino, Rhino.Geometry, Rhino.DocObjects

    On a runtime error the script's changes are undone; a script that changed nothing leaves
    the document (and its undo history) as it was.

    Args:
        script: C# source code containing a class with public static List<Guid> Run(RhinoDoc doc).
    Returns:
        JSON with status (success/compile_error/runtime_error), created GUIDs, or error trace.
    """
    payload = json.dumps({"type": "execute", "script": script}).encode('utf-8')

    try:
        return _send_and_receive(payload)
    except socket.timeout:
        return json.dumps({"status": "error", "message": "Rhino bridge timed out (>60s)."})
    except ConnectionRefusedError:
        return json.dumps({"status": "error", "message": "Connection refused. Is the RhinoAlmondBridge plugin loaded in Rhino?"})
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Bridge error: {e}"})


@mcp.tool()
def capture_conditioning_pass(
    shot: str,
    out_dir: str,
    width: int = 832,
    height: int = 480,
    passes: str = "rgb,edge,depth",
    fps: int = 16,
    chunk: int = 16,
    rgb_mode: str = "Rendered",
    edge_mode: str = "Technical",
    invert_depth: bool = False,
) -> str:
    """
    Capture RGB + edge (line drawing) + depth frames along a camera path from the LIVE Rhino
    document, as conditioning for geometry-guided video generation (Wan VACE / ControlNet).
    Depth and edges are read from the model itself, not estimated, and every frame's camera is
    recorded so the generated video can be re-projected against the source geometry.

    shot: JSON string describing the camera path (model units, usually mm). One of:
      {"type":"orbit","center":[x,y,z],"radius":r,"height":z,"frames":81,
       "start_deg":0,"end_deg":90,"lens":35,"target_height":z}
      {"type":"track","cam0":[x,y,z],"cam1":[..],"target0":[..],"target1":[..],"frames":81,"lens":35}
      {"type":"keyframes","keyframes":[{"camera":[..],"target":[..],"lens":35}, ...],"frames":81}
    Use 4n+1 frames for Wan models (17, 33, 49, 65, 81). 81 frames = 5 s at 16 fps.

    Writes to out_dir: rgb/ edge/ depth/ (f0000.png ...), rgb.mp4 / edge.mp4 / depth.mp4
    (when ffmpeg is available), camera.json (per-frame camera receipt, schema building0.camera/0.1),
    zrange.csv (per-frame depth range), doc.json, summary.json. Depth is grayscale with near = bright
    (Rhino's native convention, what Wan/ControlNet depth expects); set invert_depth for near = dark.
    The user's viewport camera is restored when the pass finishes. Returns the summary JSON.
    """
    try:
        shot_dict = json.loads(shot)
        frames = conditioning.build_path(shot_dict)
    except (ValueError, KeyError, TypeError) as e:
        return json.dumps({"status": "error", "message": f"Bad shot description: {e}"})
    pass_list = tuple(p.strip() for p in passes.split(",") if p.strip())
    try:
        summary = conditioning.capture_conditioning_pass(
            frames, out_dir, _send_and_receive, width=width, height=height, passes=pass_list,
            rgb_mode=rgb_mode, edge_mode=edge_mode, invert_depth=invert_depth, chunk=chunk, fps=fps)
    except ConnectionRefusedError:
        return json.dumps({"status": "error", "message": "Connection refused. Is the RhinoAlmondBridge plugin loaded in Rhino?"})
    except Exception as e:  # noqa: BLE001
        return json.dumps({"status": "error", "message": f"Conditioning pass failed: {e}"})
    return json.dumps(summary)


@mcp.tool()
def validate_structure(
    guids: list[str],
    structure_type: str = "beam",
    load_kn: float = 10.0,
    material: str = "Steel",
    engine: str = "auto",
    fixed_supports: bool = True,
    self_weight: bool = True,
    span_m: float | None = None,
    asset_loads: bool = False,
    scene_id: str = "",
    floor_load_kn_m2: float = 0.0,
    floor_dead_kn_m2: float = 0.0,
    design_basis: str = "en1990",
    uls_combination: str | None = None,
    connections: str = "rigid",
    stability: str = "auto",
    design_code: str = "eurocode",
    detail: bool = False,
    fabrication: str = "cold_formed",
    lateral_restraint: str = "joints",
) -> str:
    """
    Validates AI-generated geometry with a structural analysis. The native engine is stable; the
    Karamba route (engine="karamba", or auto for shells) is (BETA).
    Call this AFTER execute_rhino_script to verify the generated structure is buildable.

    engine="auto" (default) analyses line models (beams, columns, trusses, frames) with
    Almond's built-in 3D frame solver: analysis_method "native", confidence "high",
    no Karamba install needed. It is a linear-elastic first-order frame analysis with
    EN 1993-1-1 member checks (elastic moduli; flexural buckling with L_cr = member
    length; no lateral-torsional buckling), benchmarked against closed-form results
    and live Karamba runs. Models with shells, and shell/gridshell/membrane structure
    types, go to Karamba. engine="karamba" forces the Karamba route, which tries three
    pathways in strict order of confidence and always tells you which one ran:
        analysis_method "api"        — direct Karamba 3.1 API solve, confidence "high"
        analysis_method "template"   — audited capsule GHX template,  confidence "medium"
        analysis_method "rule_based" — heuristic span/slenderness rules, confidence "low"
    The verdict string names the method (e.g. "[RULE-BASED ESTIMATE, LOW CONFIDENCE] ...").
    Treat rule_based/low results as estimates, NOT finite element analysis, and say so
    when reporting to the user.

    If the structure FAILS, modify the design (add supports, increase member size,
    change material) and call execute_rhino_script + validate_structure again.
    When worst_member_guids is present, edit only those offending members instead
    of regenerating everything. Iterate up to 3 times before reporting the best attempt.

    Args:
        guids: List of Rhino object GUID strings from execute_rhino_script output.
        structure_type: Analysis template to use. Options:
            "beam"       — simple beam bending/deflection
            "truss"      — axial force/buckling analysis
            "shell"      — shell stress/displacement
            "frame"      — moment/shear frame analysis
            "canopy"     — cantilevered canopy
            "gridshell"  — large deformation gridshell
            "membrane"   — form-finding membrane
            "highrise"   — high-rise structural systems
        load_kn: Applied load in kN (default 10.0).
        material: Material type: "Steel", "S355", "Concrete", "Wood", "Aluminium" (default "Steel").
        engine: "auto" | "native" | "karamba" (see above).
        fixed_supports: True = fully fixed supports, False = pinned (rotations free).
        self_weight: include member self weight.
        span_m: structural span in meters for the L/250 limit when members are split at
            every node (e.g. a 6.2 m joist drawn as two 3.1 m segments). Native engine only.
        asset_loads: add the gravity loads of placed library assets (estimated self weight
            plus in-use contents/occupants from each asset's load entry, e.g. a filled
            bathtub) where they stand on (or hang from) the frame. Placements come from
            Rhino objects tagged with an Almond asset id, or from the scene ledger when
            scene_id is given. Native engine only; the result's "asset_loads" lists every
            placement with its load and carrying members, or why it was not applied.
        scene_id: scene ledger to read placements from (default: tagged Rhino objects).
        floor_load_kn_m2: imposed floor load in kN/m2 (e.g. 2.0 for homes, EN 1991-1-1
            category A) on every bay enclosed by beams on a level; the beams take it by the
            45-degree rule (two-way; above 2:1 one-way with triangular end strips on the short
            beams). Native engine only. A code floor load
            already covers movable furniture and people: combine it with asset_loads only for
            heavy specific items, and set load_kn to 0 to avoid double counting.
        floor_dead_kn_m2: superimposed dead load in kN/m2 (floor build-up, finishes) on the
            same bays.
        design_basis: "en1990" (default): deflection at SLS characteristic (G + Q), member
            checks at ULS 1.35 G + 1.5 Q. G = self weight, floor build-up and the weight of
            placed items; Q = load_kn, the occupancy floor load, contents and occupants.
            "unfactored" checks both at G + Q (the Karamba route's basis). Native engine.
        uls_combination: "6.10" or "6.10ab" (the worse of 6.10a and 6.10b per member). Default:
            the design code's choice (Eurocode profile: 6.10). A profile that prescribes one
            expression overrides the request (with a warning).
        design_code: design code profile for the numbers a code or National Annex sets
            (gamma_G, gamma_Q, psi_0, xi, gamma_M0, gamma_M1, deflection limit): "eurocode"
            (default, EN recommended values), any profile from list_design_codes, or "off"
            (unfactored G + Q, no partial factors; same as design_basis="unfactored").
            Results carry "design_code" with the values used and any unverified ones.
        fabrication: hollow steel sections (CHS/RHS) are "cold_formed" (default, EN 10219,
            buckling curve c) or "hot_finished" (EN 10210, curve a; a0 for S460). The difference
            is up to about 23 % in buckling resistance; use hot_finished only when specified.
        lateral_restraint: steel I-section beams are "joints" (default: unrestrained laterally
            between their joints, so lateral-torsional buckling, EN 1993-1-1 6.3.2, is checked
            with gravity loads on the top flange) or "continuous" (a deck, slab or bracing holds
            the compression flange: no LTB check). Native engine.
        detail: native engine only. Adds "members" (per member: role, length, section, ULS design
            forces N/V/M/T, governing combination and check, slenderness, chi, stress,
            utilization, SLS deflection and span/deflection ratio, pinned ends) and "supports"
            (reactions Fx..Mz at SLS and each ULS combination). Off by default to keep replies short.
        connections: "rigid" (default: every joint transmits moment) or "simple": beams are
            pinned (major-axis bending released) and braces pinned in both axes where they
            stop - not where another member carries on in line - while columns stay
            continuous. Typical bolted steel and timber framing is closer to "simple"; rigid
            joints can flatter beam deflection. A curve's user text almond:release = "pinned" |
            "pinned_start" | "pinned_end" | "rigid" overrides either mode. Native engine.
        stability: "auto" (default): elastic critical load factor alpha_cr for every ULS
            combination (EN 1993-1-1 5.2.1) and sway imperfections phi = 1/200 x alpha_h x alpha_m
            (5.3.2, m per sway direction: columns with at least half their row's average load)
            in +/-x and +/-y; alpha_cr < 10 runs a second-order (P-Delta) ULS analysis with local
            bow imperfections e0/L (Table 5.1) on the members 5.3.2(6) names, alpha_cr <= 1 fails
            as unstable. "off": first-order without imperfections.
    Prefer calling get_construction_guidance BEFORE generating the geometry:
    pick a real construction system and size members from its depth/spacing
    rules. This tool cross-checks the analyzed span against that same library
    and appends a "construction_check" object (matching_systems with
    fits_span and suggested member depths, plus warnings when the span falls
    outside every curated system's range for this structure_type/material).

    Returns:
        JSON from the bridge plus the construction_check. Top-level fields: status,
        passed, verdict (text), suggestions, confidence ("high"|"medium"|"low"),
        warnings, and worst_member_guids
        (up to 5 Rhino GUIDs of the most over-utilized members — edit those
        first). status is one of:
            "pass" / "fail"  — the configured checks ran; passed is true / false.
            "indicative"     — native engine, Concrete/Wood/Aluminium: forces,
                               deflection and stability are computed but member
                               capacity is not checked to that material's code, so
                               there is no pass/fail (passed is null, confidence
                               "low"). A deflection or stability failure still
                               returns "fail".
            "unavailable"    — Karamba route: the setup needs the Karamba API and
                               Karamba could not solve it; no estimate was
                               substituted (no verdict).
            "incomplete"     — Karamba route: the API solve ran but returned no
                               deflection or utilization, so it cannot establish a
                               pass (passed is false).
            "error"          — bad input or no bridge; see message.
        Runs with status pass, fail or indicative are recorded for
        export_structural_report. The results object carries the numbers: max_deflection_mm (native:
        the governing member's deflection relative to its supports, i.e. the largest
        deflection / limit; for beam/frame every member is checked against its own span, and a
        frame working as a surface (vault, gridshell, arch) globally against the span between its
        supports and locally per member between joints; governing_deflection {member, kind
        (member|global|local), span_m, limit_mm} names it; largest_deflection_mm and
        max_displacement_mm, the absolute maximum, alongside), deflection_limit_mm and span_m
        (the governing member's), storey_drift (native: per storey drift vs h/300, a
        project default; fails the check except for structure_type "truss"), utilization_ratio,
        max_stress_mpa, yield_stress_mpa,
        analysis_method ("native"|"api"|"template"|"rule_based"), reactions_kn
        (total vertical reaction, api path only), and per_element_utilization —
        a list of {source_guids, utilization} entries (utilization 1.0 = at
        capacity) keyed back to the Rhino objects that produced each element.
    """
    engine = (engine or "auto").lower()
    if engine not in ("auto", "native", "karamba"):
        return json.dumps({"status": "error", "message": "engine must be 'auto', 'native' or 'karamba'."})
    request = {
        "type": "validate",
        "guids": guids,
        "structure_type": structure_type,
        "load_kn": load_kn,
        "material": material,
    }
    if not fixed_supports:
        request["fixed_rotations"] = False
    if not self_weight:
        request["self_weight"] = False

    result, note = None, None
    spec = None
    floor, err = _floor_spec(floor_load_kn_m2, floor_dead_kn_m2, engine)
    if err:
        return json.dumps({"status": "error", "message": err})
    try:
        native_structure.combinations(design_basis, uls_combination, design_code)
        if (connections or "rigid").lower() not in native_structure.CONNECTIONS:
            raise ValueError("connections must be 'rigid' or 'simple'.")
        if (stability or "auto").lower() not in ("auto", "off"):
            raise ValueError("stability must be 'auto' or 'off'.")
    except ValueError as e:
        return json.dumps({"status": "error", "message": str(e)})
    if asset_loads:
        if engine == "karamba":
            return json.dumps({"status": "error", "message": "asset_loads needs the native engine (engine='auto' or 'native')."})
        spec, err = _asset_load_spec(scene_id)
        if err:
            return json.dumps({"status": "error", "message": err})
    if engine == "native" or (engine == "auto" and structure_type.lower() not in KARAMBA_ONLY_TYPES):
        result, note = _native_validation(guids, structure_type, load_kn, material, fixed_supports,
                                          self_weight, span_m, required=engine == "native", asset_spec=spec,
                                          floor_spec=floor, design=(design_basis, uls_combination, design_code),
                                          connections=connections, stability=stability, detail=detail,
                                          fabrication=fabrication, lateral_restraint=lateral_restraint)
        if isinstance(result, str):          # hard error (explicit native request, or no bridge)
            return result
    if result is None:
        try:
            response = _send_and_receive(json.dumps(request).encode('utf-8'), timeout=60.0)
        except socket.timeout:
            return json.dumps({"status": "error", "message": "Structural validation timed out (>60s)."})
        except ConnectionRefusedError:
            return json.dumps({"status": "error", "message": "Connection refused. Is the RhinoAlmondBridge plugin loaded in Rhino?"})
        except Exception as e:
            return json.dumps({"status": "error", "message": f"Bridge error: {e}"})
        try:
            result = json.loads(response)
        except Exception:
            return response
        if note and isinstance(result, dict):
            result.setdefault("warnings", []).append(note)
        if (spec or floor) and isinstance(result, dict):
            result.setdefault("warnings", []).append(
                "Asset and floor loads were not applied: the Karamba route does not take them.")
        if note and isinstance(result, dict) and (design_basis or "").lower() == "en1990":   # fell back from native
            result.setdefault("warnings", []).append(
                "The Karamba route checks unfactored loads; EN 1990 combinations apply to the native engine only.")

    # Attach the constructibility cross-check (curated construction-system
    # span/depth guidance), then persist the run in the state DB so
    # export_structural_report can render an auditable history. Neither step
    # may ever break validation itself.
    try:
        if isinstance(result, dict) and result.get("status") in RECORDED_STATUSES:
            span = None
            results_block = result.get("results")
            if isinstance(results_block, dict):
                span = results_block.get("span_m")
            try:
                check = construction_library.assess_span(structure_type, material, span)
                result["construction_check"] = check
                if check.get("warnings"):
                    result.setdefault("warnings", [])
                    result["warnings"].extend(check["warnings"])
            except Exception:
                pass
            settings = _run_settings(result, engine=engine, fixed_supports=fixed_supports, self_weight=self_weight,
                                     span_m=span_m, floor_load_kn_m2=floor_load_kn_m2,
                                     floor_dead_kn_m2=floor_dead_kn_m2, asset_loads=asset_loads,
                                     design_basis=design_basis, uls_combination=uls_combination,
                                     design_code=design_code, connections=connections, stability=stability,
                                     fabrication=fabrication)
            retrieval_store.record_validation_run(request, result, guids, settings)
    except Exception:
        pass
    return json.dumps(result)


KARAMBA_ONLY_TYPES = ("shell", "gridshell", "membrane")
RECORDED_STATUSES = ("pass", "fail", "indicative")     # runs with numbers worth reporting


def _run_settings(result: dict, **requested) -> dict:
    """The options a validate_structure run was made with, as the report needs them.

    Native runs record what the solver actually applied (design code, ULS expression, connection
    and stability outcome, floor and asset load totals); the Karamba route takes none of these, so
    only the requested values are kept, flagged as not applied."""
    res = result.get("results") if isinstance(result.get("results"), dict) else {}
    native = res.get("analysis_method") == "native"
    out = {k: v for k, v in requested.items() if v is not None}
    out["applied_by"] = "native" if native else "karamba"
    if not native:
        return out
    code = result.get("design_code") or {}
    if code:
        out["design_code_name"] = code.get("name")
        out["uls_expression"] = code.get("uls_expression")
        ratio = (code.get("values") or {}).get("deflection_limit_ratio")
        if ratio:
            out["deflection_limit_ratio"] = ratio
        if code.get("unverified"):
            out["design_code_unverified"] = list(code["unverified"])
    out["design_basis"] = res.get("design_basis", out.get("design_basis"))
    conn = res.get("connections") or {}
    if conn:
        out["connections"] = conn.get("mode", out.get("connections"))
        out["pinned_ends"] = conn.get("pinned_ends", 0)
    stab = res.get("stability") or {}
    if stab:
        out["stability"] = stab.get("mode", out.get("stability"))
        out["stability_method"] = stab.get("method")
        if stab.get("min_alpha_cr") is not None:
            out["min_alpha_cr"] = stab["min_alpha_cr"]
    if res.get("support_mode"):
        out["support_mode"] = res["support_mode"]
    out["support_points"] = len(res.get("support_points_m") or [])
    floor = result.get("floor_loads") or {}
    if floor:
        out["floor_area_m2"] = floor.get("area_m2", 0.0)
        out["floor_load_kn"] = floor.get("total_kn", 0.0)
    assets = result.get("asset_loads") or {}
    if assets:
        out["asset_loads_applied"] = assets.get("applied", 0)
        out["asset_load_kn"] = assets.get("total_kn", 0.0)
    return out


def _structural_loads_path() -> Path:
    return Path(GENERATED_LIBRARY_DIR) / "structural-loads.json"


def _asset_load_spec(scene_id: str = ""):
    """Placements + load table + catalogue facts for asset loads: (spec, None) or (None, error)."""
    try:
        table = asset_loads.LoadTable(_structural_loads_path())
    except Exception as e:
        return None, f"The asset load table is unavailable ({e})."
    if scene_id:
        try:
            placements = asset_loads.placements_from_scene(retrieval_store.scene_instances(scene_id))
        except KeyError as e:
            return None, str(e).strip("'")
    else:
        try:
            reply = json.loads(_send_and_receive(json.dumps({"type": "asset_placements"}).encode('utf-8'), timeout=60.0))
        except ConnectionRefusedError:
            return None, "Connection refused. Is the RhinoAlmondBridge plugin loaded in Rhino?"
        except Exception as e:
            return None, f"Could not read asset placements from Rhino ({e})."
        if not isinstance(reply, dict) or reply.get("status") != "ok":
            return None, "This bridge version cannot export asset placements (update almondbridge)."
        placements = reply.get("placements") or []
    catalogue = structure_study.asset_catalogue(placements, generated_asset_indexer.get)
    return {"placements": placements, "table": table, "catalogue": catalogue}, None


def _floor_spec(imposed, dead, engine):
    """(spec | None, error | None) for floor area loads."""
    imposed, dead = float(imposed or 0.0), float(dead or 0.0)
    if imposed < 0 or dead < 0 or not (math.isfinite(imposed) and math.isfinite(dead)):
        return None, "Floor loads must be finite and non-negative (kN/m2)."
    if not imposed and not dead:
        return None, None
    if engine == "karamba":
        return None, "Floor loads need the native engine (engine='auto' or 'native')."
    return {"imposed": imposed, "dead": dead}, None


def _native_validation(guids, structure_type, load_kn, material, fixed_supports, self_weight, span_m, required,
                       asset_spec=None, floor_spec=None, design=("en1990", None, "eurocode"), connections="rigid",
                       stability="auto", detail=False, fabrication="cold_formed", lateral_restraint="joints"):
    """Native frame check on the bridge's exported line model.

    Returns (result_dict, None) when it ran, (None, note) to fall back to the Karamba
    route with a note, or (json_error_string, None) when it must stop (explicit native
    request that cannot run, or no bridge)."""
    def unavailable(msg):
        if required:
            return json.dumps({"status": "error", "message": msg}), None
        return None, msg + " Fell back to the Karamba route."
    try:
        reply = json.loads(_send_and_receive(
            json.dumps({"type": "structure_model", "guids": guids}).encode('utf-8'), timeout=60.0))
    except socket.timeout:
        return unavailable("Exporting the structural model timed out.")
    except ConnectionRefusedError:
        return json.dumps({"status": "error", "message": "Connection refused. Is the RhinoAlmondBridge plugin loaded in Rhino?"}), None
    except Exception as e:
        return unavailable(f"The bridge could not export a structural model ({e}).")
    if not isinstance(reply, dict) or reply.get("status") != "ok" or "members" not in reply:
        return unavailable("This bridge version cannot export structural models (update almondbridge).")
    if reply.get("shells"):
        return unavailable(f"The model contains {reply['shells']} shell element(s), which the native frame solver does not analyse.")
    if not reply["members"]:
        return unavailable("No line members found for the given GUIDs.")
    try:
        result = native_structure.validate(reply, structure_type.lower(), load_kn, material,
                                           fixed_supports=fixed_supports, self_weight=self_weight, span_m=span_m,
                                           asset_loads=asset_spec, floor_loads=floor_spec,
                                           design_basis=design[0], uls=design[1], connections=connections,
                                           stability=stability, design_code=design[2], detail=detail,
                                           fabrication=fabrication, lateral_restraint=lateral_restraint)
    except ValueError as e:
        return json.dumps({"status": "error", "message": str(e)}), None
    return result, None


@mcp.tool(annotations=READ_ONLY)
def list_design_codes() -> str:
    """
    Lists the design code profiles validate_structure / visualize_structure accept as design_code.

    A profile holds the numbers a design code or National Annex sets (load factors gamma_G,
    gamma_Q, psi_0, xi; the ULS expression; material factors gamma_M0, gamma_M1; the deflection
    limit; suggested imposed floor loads), each with its source clause and a verified flag.
    "eurocode" (EN recommended values) is built in and the default; "off" is unfactored mechanics.
    Practices add National Annex profiles as JSON files in user_dir (see docs/design-codes.md).
    Unverified values are allowed but flagged in every result that uses them.

    Returns JSON: default, profiles [{id, name, basis, origin, verified, unverified,
    uls_expression, uls_default, deflection_limit_ratio, imposed_floor_kn_m2}], problems
    (files that failed validation), user_dir.
    """
    return json.dumps(design_codes.listing())


@mcp.tool()
def visualize_structure(
    guids: list[str] | None = None,
    load_kn: float = 10.0,
    material: str = "Steel",
    beam_diameter_mm: float | None = None,
    beam_wall_mm: float | None = None,
    self_weight: bool = True,
    fixed_supports: bool = True,
    deflection_limit_ratio: float | None = None,
    span_m: float | None = None,
    color_by: str = "displacement",
    scale: float | None = None,
    reveal: float = 1.0,
    reanalyze: bool = True,
    physics: bool = True,
    display_guids: list[str] | None = None,
    title: str = "",
    clear: bool = False,
    engine: str = "auto",
    asset_loads: bool = False,
    scene_id: str = "",
    floor_load_kn_m2: float = 0.0,
    floor_dead_kn_m2: float = 0.0,
    design_basis: str = "en1990",
    uls_combination: str | None = None,
    connections: str = "rigid",
    stability: str = "auto",
    design_code: str = "eurocode",
    fabrication: str = "cold_formed",
    view: str = "deflection",
    lateral_restraint: str = "joints",
    structure_type: str = "beam",
) -> str:
    """
    Run a live structural analysis on a line model and SHOW it in every Rhino viewport:
    the undeformed wireframe, the exaggerated deformed shape coloured blue -> red by
    displacement (or by utilization), supports, load arrows and a legend panel with
    max deflection, the L/limit check and PASS/FAIL. Nothing is baked into the document.

    Use it to make structural behaviour visible while designing: model the structural
    axes as curves, include Rhino point objects at the supports, call this tool, then
    fix the members it shows in red (add a column, shorten a cantilever, upsize the
    section via beam_diameter_mm) and call it again. validate_structure gives the
    auditable verdict; this tool is the visual, iterative view of the same solve.

    Args:
        guids: Curve GUIDs of the structural axes plus point GUIDs marking supports
            (see fixed_supports). Without points, the lowest nodes are supported.
        load_kn: Total imposed load in kN, shared equally by the free nodes (-Z).
        material: "Steel", "S355", "Concrete", "Wood", "Aluminium".
        beam_diameter_mm, beam_wall_mm: circular hollow section for every member
            (default: inferred / CHS 114.3x4).
        self_weight: include gravity.
        fixed_supports: True = fully fixed supports, False = pinned (rotations free).
        deflection_limit_ratio: span/ratio limit, e.g. 250 for L/250. Default: the design code's
            limit (Eurocode profile: 250).
        span_m: reference span in meters for the limit (default: longest member).
            Set it when members are split at every node, e.g. a 6.2 m joist drawn
            as two 3.1 m segments.
        color_by: "displacement" or "utilization".
        scale: deformation exaggeration; omit for automatic (~6% of span).
        reveal: 0..1 fraction of members drawn (for staged construction playback).
        reanalyze: False re-uses the last solve and only changes the display
            (scale / color_by / reveal / physics / title) - cheap enough to animate.
        physics: False draws the same members as plain geometry with no analysis
            overlay ("physics off"), for before/after comparisons.
        display_guids: draw only these members (e.g. one frame line for a section
            view); the analysis still covers every member in guids.
        title: legend title.
        clear: remove the overlay.
        engine: "auto" (default: Almond's native frame solver, no Karamba needed; Karamba
            when the selection has shells or the bridge cannot export a model),
            "native" or "karamba".
        asset_loads, scene_id: add the loads of placed library assets (native engine), as in
            validate_structure; loaded points are drawn with load arrows.
        floor_load_kn_m2, floor_dead_kn_m2: floor area loads on every enclosed bay, as in
            validate_structure.
        design_basis, uls_combination, design_code: as in validate_structure; the overlay draws
            the SLS deflected shape coloured by the ULS utilization envelope.
        connections: "rigid" or "simple", as in validate_structure; pinned ends are drawn
            as small circles.
        stability: "auto" or "off", as in validate_structure.
        view: "deflection" (default) or "buckling": draw the first buckling mode of the
            governing ULS combination with its alpha_cr (STABLE >= 10, SWAY-SENSITIVE 1-10,
            UNSTABLE <= 1) instead of the deflected shape.
        structure_type: as in validate_structure (sets the reference span; storey drift is
            checked for every type except "truss"). With the same inputs the overlay's PASS/FAIL
            is validate_structure's native verdict.

    Returns JSON: status ("pass"|"fail"|"indicative"|"error"|"cleared"), max_deflection_mm
    (native: each member's deflection relative to its supports, the value checked against
    deflection_limit_mm, as in validate_structure), max_displacement_mm (absolute, incl. column
    shortening and sway; it scales the drawing), storey_drift, failures, class4_members, span_m,
    max_utilization, scale, per-element {source_guids, max_displacement_mm, utilization}, warnings.
    The native engine reports analysis_method "native"; engine="karamba" (BETA) needs
    Karamba3D 3.1 (the trial caps models at 20 beam elements).
    """
    if not clear and not guids:
        return json.dumps({"status": "error", "message": "Provide the curve (and support point) GUIDs to analyse."})
    if color_by not in ("displacement", "utilization"):
        return json.dumps({"status": "error", "message": "color_by must be 'displacement' or 'utilization'."})
    engine = (engine or "auto").lower()
    if engine not in ("auto", "native", "karamba"):
        return json.dumps({"status": "error", "message": "engine must be 'auto', 'native' or 'karamba'."})
    if deflection_limit_ratio is None:
        try:
            deflection_limit_ratio = native_structure.design_profile(design_basis, design_code).deflection_limit_ratio
        except ValueError as e:
            return json.dumps({"status": "error", "message": str(e)})
    request = {
        "type": "structure_view",
        "guids": guids or [],
        "load_kn": load_kn,
        "material": material,
        "self_weight": self_weight,
        "fixed_rotations": fixed_supports,
        "deflection_limit_ratio": deflection_limit_ratio,
        "color_by": color_by,
        "reveal": max(0.0, min(1.0, reveal)),
        "reanalyze": reanalyze,
        "physics": physics,
        "clear": clear,
    }
    if beam_diameter_mm is not None:
        request["beam_diameter_mm"] = beam_diameter_mm
        request["beam_wall_mm"] = beam_wall_mm if beam_wall_mm is not None else beam_diameter_mm / 20.0
    if scale is not None:
        request["scale"] = scale
    if span_m is not None:
        request["span_m"] = span_m
    if display_guids:
        request["display_guids"] = display_guids
    if title:
        request["title"] = title
    global _VIEW_ENGINE
    note = None
    spec = None
    floor = None
    if not clear and reanalyze:
        floor, err = _floor_spec(floor_load_kn_m2, floor_dead_kn_m2, engine)
        if err:
            return json.dumps({"status": "error", "message": err})
        try:
            native_structure.combinations(design_basis, uls_combination, design_code)
            if (connections or "rigid").lower() not in native_structure.CONNECTIONS:
                raise ValueError("connections must be 'rigid' or 'simple'.")
            if (stability or "auto").lower() not in ("auto", "off"):
                raise ValueError("stability must be 'auto' or 'off'.")
            if (view or "deflection").lower() not in ("deflection", "buckling"):
                raise ValueError("view must be 'deflection' or 'buckling'.")
            if (view or "").lower() == "buckling" and engine == "karamba":
                raise ValueError("view='buckling' needs the native engine.")
        except ValueError as e:
            return json.dumps({"status": "error", "message": str(e)})
    if asset_loads and not clear and reanalyze:
        if engine == "karamba":
            return json.dumps({"status": "error", "message": "asset_loads needs the native engine (engine='auto' or 'native')."})
        spec, err = _asset_load_spec(scene_id)
        if err:
            return json.dumps({"status": "error", "message": err})
    if not clear and engine != "karamba" and not (not reanalyze and _VIEW_ENGINE == "api"):
        if not reanalyze and _VIEW_ENGINE == "native":
            draw = {k: v for k, v in request.items() if k not in ("guids", "reanalyze", "clear")}
            draw["type"] = "structure_draw"
            if _VIEW_VERDICT:
                draw["verdict_status"] = _VIEW_VERDICT["status"]
            out = _bridge_call(draw, 30.0)
            try:
                parsed = json.loads(out)
            except Exception:
                return out
            if _VIEW_VERDICT and isinstance(parsed, dict) and parsed.get("status") in ("pass", "fail", "indicative"):
                _apply_verdict(parsed, _VIEW_VERDICT)       # an older bridge judges the absolute displacement
            return json.dumps(parsed)
        reply, note = _native_view(request, guids, required=engine == "native", asset_spec=spec, floor_spec=floor,
                                   design=(design_basis, uls_combination, design_code), connections=connections,
                                   stability=stability, view=view, fabrication=fabrication,
                                   lateral_restraint=lateral_restraint,
                                   structure_type=structure_type)
        if reply is not None:
            return reply
    out = _bridge_call(request, 90.0)
    if clear:
        _VIEW_ENGINE = None
    elif reanalyze:
        _VIEW_ENGINE = "api"
    if note:
        try:
            parsed = json.loads(out)
            parsed.setdefault("warnings", []).append(note)
            out = json.dumps(parsed)
        except Exception:
            pass
    return out


_VIEW_ENGINE: str | None = None   # which engine drew the current overlay ("native" | "api")
_VIEW_VERDICT: dict | None = None  # the native checks' verdict for the overlay on screen


def _apply_verdict(reply: dict, verdict: dict) -> None:
    """Replace the bridge's own PASS/FAIL (older bridges judge the absolute nodal displacement, column
    shortening and sway included, against span/limit, and ignore Class 4 sections) with the native
    checks' verdict: member deflection relative to its supports and against each member's own span (the
    governing member named), Class 4 sections and thin webs, utilization and storey drift, as
    validate_structure judges them."""
    reply["status"] = verdict["status"]
    reply["passed"] = verdict["passed"]
    for key in ("max_deflection_mm", "largest_deflection_mm", "deflection_measure", "governing_deflection",
                "deflection_limit_mm", "span_m", "failures", "class4_members", "shear_buckling_members",
                "utilization_combination"):
        if key in verdict:
            reply[key] = verdict[key]
    drift = verdict["storey_drift"]
    reply["storey_drift"] = {k: drift.get(k) for k in ("checked", "limit_ratio", "basis", "max_drift_mm",
                                                        "utilization", "governing")}


def _bridge_call(message: dict, timeout: float) -> str:
    try:
        return _send_and_receive(json.dumps(message).encode('utf-8'), timeout=timeout)
    except socket.timeout:
        return json.dumps({"status": "error", "message": f"Structure view timed out (>{timeout:.0f}s)."})
    except ConnectionRefusedError:
        return json.dumps({"status": "error", "message": "Connection refused. Is the RhinoAlmondBridge plugin loaded in Rhino?"})
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Bridge error: {e}"})


def _native_view(request: dict, guids, required: bool, asset_spec=None, floor_spec=None, design=("en1990", None, "eurocode"),
                 connections="rigid", stability="auto", view="deflection", fabrication="cold_formed",
                 lateral_restraint="joints", structure_type="beam"):
    """Solve natively and draw through the bridge's structure_draw overlay.

    Returns (reply_json, None) when it ran or must stop, (None, note) to fall back to Karamba."""
    global _VIEW_ENGINE, _VIEW_VERDICT

    def unavailable(msg):
        if required:
            return json.dumps({"status": "error", "message": msg}), None
        return None, msg + " Fell back to the Karamba route."
    try:
        model = json.loads(_send_and_receive(
            json.dumps({"type": "structure_model", "guids": guids}).encode('utf-8'), timeout=60.0))
    except ConnectionRefusedError:
        return json.dumps({"status": "error", "message": "Connection refused. Is the RhinoAlmondBridge plugin loaded in Rhino?"}), None
    except Exception as e:
        return unavailable(f"The bridge could not export a structural model ({e}).")
    if not isinstance(model, dict) or model.get("status") != "ok" or "members" not in model:
        return unavailable("This bridge version cannot export structural models (update almondbridge).")
    if model.get("shells"):
        return unavailable(f"The model contains {model['shells']} shell element(s), which the native frame solver does not analyse.")
    if not model["members"]:
        return json.dumps({"status": "error", "message": "No curve members found for the given GUIDs."}), None
    try:
        result, span = native_structure.view_result(
            model, request["load_kn"], request["material"], fixed_supports=request["fixed_rotations"],
            self_weight=request["self_weight"], diameter_mm=request.get("beam_diameter_mm"),
            wall_mm=request.get("beam_wall_mm"), span_m=request.get("span_m"), asset_loads=asset_spec,
            floor_loads=floor_spec, design_basis=design[0], uls=design[1], connections=connections,
            stability=stability, view=view, design_code=design[2], fabrication=fabrication,
            lateral_restraint=lateral_restraint,
            structure_type=(structure_type or "beam").lower(), limit_ratio=request.get("deflection_limit_ratio"))
    except native_structure.InstabilityError as e:
        return json.dumps({"status": "fail", "analysis_method": "native", "message": str(e),
                           "stability": e.report, "hint": "view='buckling' draws the buckling mode."}), None
    except native_structure.fs.MechanismError as e:
        return json.dumps({"status": "fail", "analysis_method": "native", "message": str(e),
                           "mechanism_nodes": len(e.nodes)}), None
    except ValueError as e:
        return json.dumps({"status": "error", "message": str(e)}), None
    draw, reports = structure_study.draw_message(request, result, span)
    report, floor_report, combos = reports["asset_loads"], reports["floor_loads"], reports["combinations"]
    conn_report, stab_report, buckling = reports["connections"], reports["stability"], reports["buckling"]
    code_report, verdict = reports["design_code"], reports["verdict"]
    out = _bridge_call(draw, 60.0)
    try:
        parsed = json.loads(out)
    except Exception:
        return out, None
    if isinstance(parsed, dict) and parsed.get("status") in ("pass", "fail", "indicative"):
        _VIEW_ENGINE = "native"
        parsed["warnings"] = result["warnings"]
        if report is not None:
            parsed["asset_loads"] = report
        if floor_report is not None:
            parsed["floor_loads"] = floor_report
        if combos:
            parsed["combinations"] = combos
        if conn_report:
            parsed["connections"] = conn_report
        if stab_report:
            parsed["stability"] = stab_report
        if code_report:
            parsed["design_code"] = code_report
        if verdict:
            _apply_verdict(parsed, verdict)                 # the native checks decide, not the bridge's legend
        _VIEW_VERDICT = verdict
        if buckling:
            # a mode shape has no magnitude: the bridge's deflection-limit verdict is meaningless here
            parsed["buckling"] = buckling
            parsed["passed"] = buckling["alpha_cr"] > 1.0
            parsed["status"] = "pass" if parsed["passed"] else "fail"
            parsed.pop("max_displacement_mm", None)
        parsed["nodes"] = len({tuple(p) for e in result["elements"] for p in (e["start_m"], e["end_m"])})
    elif not required:
        # a bridge without structure_draw: fall back to the Karamba overlay
        return None, "This bridge version cannot draw native results (update almondbridge)."
    return json.dumps(parsed), None


def _run_result_label(run: dict) -> str:
    status = run.get("status") or ("pass" if run["passed"] else "fail")
    return {"pass": "PASS", "fail": "FAIL", "indicative": "INDICATIVE"}.get(status, status.upper())


def _run_setting_lines(run: dict) -> list[str]:
    """Report bullets for the loads and design settings a run was made with."""
    st = run.get("settings") or {}
    members = f"- input: {run['member_count']} member(s)"
    objects = run.get("object_count") or run["member_count"]
    if objects != run["member_count"]:
        members += f" from {objects} object(s)"
    if st.get("support_points"):
        members += f", {st['support_points']} support point(s)"
    lines = [members + f", material {run['material']}"]
    if not st:
        lines.append(f"- loads: {run['load_kn']:.1f} kN (other settings were not recorded for this older run)")
        return lines
    loads = [f"point load {run['load_kn']:.1f} kN"]
    imposed, dead = st.get("floor_load_kn_m2") or 0.0, st.get("floor_dead_kn_m2") or 0.0
    if imposed or dead:
        floor = f"floor {imposed:g} kN/m2 imposed + {dead:g} kN/m2 dead"
        if "floor_load_kn" in st:
            floor += f" ({st['floor_load_kn']:.1f} kN over {st.get('floor_area_m2', 0.0):.1f} m2)"
        loads.append(floor)
    if st.get("asset_loads"):
        if "asset_load_kn" in st:
            loads.append(f"asset loads {st['asset_load_kn']:.1f} kN from {st.get('asset_loads_applied', 0)} placement(s)")
        else:
            loads.append("asset loads requested")
    loads.append("self weight" if st.get("self_weight", True) else "no self weight")
    lines.append("- loads: " + ", ".join(loads))
    if st.get("applied_by") == "native":
        code = st.get("design_code_name") or st.get("design_code", "eurocode")
        design = f"- design: {code}, basis {st.get('design_basis', 'en1990')}"
        if st.get("uls_expression"):
            design += f", ULS {st['uls_expression']}"
        if st.get("deflection_limit_ratio"):
            design += f", deflection limit span/{st['deflection_limit_ratio']:g}"
        if st.get("design_code_unverified"):
            design += f" (unverified values: {', '.join(st['design_code_unverified'])})"
        lines.append(design)
        conn = f"- connections: {st.get('connections', 'rigid')}"
        if st.get("pinned_ends"):
            conn += f" ({st['pinned_ends']} pinned member end(s))"
        conn += f"; supports {st.get('support_mode', 'fixed' if st.get('fixed_supports', True) else 'pinned')}"
        lines.append(conn)
        stab = f"- stability: {st.get('stability', 'auto')}"
        if st.get("stability_method"):
            stab += f", {st['stability_method']}"
        if st.get("min_alpha_cr") is not None:
            stab += f" (min alpha_cr {st['min_alpha_cr']:.2f})"
        lines.append(stab)
    else:
        lines.append("- design: Karamba route: unfactored G + Q, deflection limit L/250, material yield strength; "
                     "floor and asset loads, design code, connections and stability options are not applied")
    return lines


def _render_validation_report(runs: list[dict]) -> str:
    """Markdown report of persisted validate_structure runs, newest first."""
    from datetime import datetime, timezone

    lines = [
        "# Structural validation report",
        "",
        f"Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} "
        f"by almond-mcp. {len(runs)} run(s), newest first.",
        "",
        "## How a run works",
        "",
        "`validate_structure` reads the referenced Rhino geometry through the bridge",
        "and analyses it on one of two routes (each run below names its method):",
        "",
        "- **native**: Almond's built-in linear-elastic 3D frame solver, the default",
        "  for line models (beams, columns, trusses, frames). Deflection is checked at",
        "  SLS against span/limit and members at ULS (EN 1993-1-1 checks), with the",
        "  load factors, ULS expression and deflection limit of the run's design code",
        "  profile (Eurocode recommended values: L/250). Steel runs get a pass/fail at",
        "  confidence *high*. Concrete, timber and aluminium runs are **indicative**:",
        "  forces, deflection and stability are computed, but member capacity is not",
        "  checked to that material's code, so there is no pass/fail (confidence",
        "  *low*); a deflection or stability failure still fails the run.",
        "- **Karamba**: shells, gridshells and membranes, or engine=\"karamba\". It",
        "  tries three pathways in strict order of confidence:",
        "  1. **api**: direct Karamba 3.1 solve (real FEA), confidence *high*;",
        "  2. **template**: audited capsule GHX definition, confidence *medium*;",
        "  3. **rule_based**: span/slenderness heuristics (UDL `w = load/span`,",
        "     `5wL^4/384EI`), confidence *low*. An estimate, not FEA.",
        "",
        "  Karamba runs check unfactored loads: deflection within **L/250** of the",
        "  detected span and utilization below the material's yield strength (S235,",
        "  fy = 235 MPa, for plain \"Steel\").",
        "",
        "Each run's loads, design code, connections and stability are listed under",
        "Run details. *members* counts structural members; support points and other",
        "objects passed in are not counted as members.",
        "",
        "## Runs",
        "",
        "| # | when (UTC) | type | method | confidence | span m | defl mm | limit mm | util | reactions kN | members | result |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for run in runs:
        lines.append(
            f"| {run['id']} | {run['ran_at'][:16].replace('T', ' ')} "
            f"| {run['structure_type']} | {run['analysis_method']} "
            f"| {run['confidence']} | {run['span_m']:.1f} "
            f"| {run['max_deflection_mm']:.2f} | {run['deflection_limit_mm']:.1f} "
            f"| {run['utilization_ratio']:.2f} | {run['reactions_kn']:.2f} "
            f"| {run['member_count']} | {_run_result_label(run)} |"
        )
    lines.append("")
    lines.append("## Run details")
    for run in runs:
        label = _run_result_label(run)
        if label == "INDICATIVE":
            label = "INDICATIVE, no pass/fail"
        lines += [
            "",
            f"### Run {run['id']} — {run['structure_type']}, {run['analysis_method']} ({label})",
            "",
            *_run_setting_lines(run),
            f"- verdict: {run['verdict']}",
        ]
        if run["warnings"]:
            lines.append("- warnings:")
            lines += [f"  - {w}" for w in run["warnings"]]
    lines += [
        "",
        "## Reading the numbers",
        "",
        "- native and **api** runs are finite element analysis. reactions_kn should",
        "  equal the applied load plus self-weight (equilibrium); on the Karamba route",
        "  it is populated on the api path only.",
        "- INDICATIVE runs report utilization against the characteristic strength,",
        "  without material factors, for comparison only: have the members designed",
        "  to the material's own code.",
        "- Karamba **api** runs only: karambaCommon 3.1.60519 (issue #6) may",
        "  read max_deflection and per-element utilization as 0.0 due to",
        "  signature drift; trust reactions and stability diagnostics and",
        "  cross-check deflection against the rule_based estimate. This does",
        "  not affect native runs.",
        "- rule_based results are labeled LOW CONFIDENCE for a reason: treat",
        "  them as sanity checks, not engineering.",
        "",
    ]
    return "\n".join(lines)


@mcp.tool()
def set_support_type(guids: list[str], support: str = "") -> str:
    """
    Sets the support type of Rhino support points for the structural check.

    Supports are the Rhino point objects included with the structure when calling validate_structure or
    visualize_structure. This writes the type as almond:support user text on each point (undoable in
    Rhino); points without one take the run's default (fixed_supports: fixed, or pinned).

    support: "fixed" (all six), "pinned" (translations), "roller" (vertical only: slides in plan),
    "roller-x" / "roller-y" (vertical + the other horizontal: slides along x / y), "spring" with
    stiffnesses, all in global axes. Springs: kx ky kz in kN/m, rx ry rz in kNm/rad, and a sprung
    direction is no longer rigid, e.g. "spring kz=50000" (soil), "fixed rx=8000 ry=8000" (semi-rigid
    base), "roller-x kz=5000" (elastic bearing). "" or "default" removes the type.

    The native engine applies every type; the Karamba route holds sprung directions rigid. A support
    point part-way along a member splits the member there. Results report support_types and each
    support's reactions (a spring's reaction is its force on the structure).
    """
    spec = (support or "").strip()
    if not guids:
        return json.dumps({"status": "error", "message": "Give the GUIDs of the Rhino point objects to set."})
    if spec.lower() in ("", "default"):
        spec = ""
    else:
        try:
            spec = native_structure.parse_support(spec)[2]
        except ValueError as exc:
            return json.dumps({"status": "error", "message": f"Support '{support}' not understood ({exc}). Types: fixed, "
                               "pinned, roller, roller-x, roller-y, spring; springs kx ky kz (kN/m), rx ry rz (kNm/rad)."})
    return _bridge_call({"type": "set_support", "guids": list(guids), "spec": spec}, 30.0)


@mcp.tool()
def export_structural_report(path: str = "", limit: int = 50) -> str:
    """
    Renders the persisted validate_structure history to a Markdown report.

    Every validate_structure call that returns pass, fail or indicative is
    recorded in the local state database (inputs, loads and design settings,
    analysis method, confidence, numbers, warnings). This tool writes them to a
    .md file, newest first, with an explanation of the analysis routes and pass
    criteria. Indicative runs (native concrete, timber, aluminium) are labelled
    INDICATIVE: they carry no pass/fail.

    Args:
        path: Output file path. Default:
            <user data dir>/reports/structural-validation-<timestamp>.md
        limit: Maximum number of runs to include (default 50, max 500).
    Returns:
        JSON with the report path and run count.
    """
    from datetime import datetime, timezone

    try:
        runs = retrieval_store.list_validation_runs(limit=limit)
        if not runs:
            return json.dumps({
                "status": "error",
                "message": "No validation runs recorded yet - call validate_structure first.",
            })
        target = Path(path) if path else (
            paths.user_data_dir() / "reports" /
            f"structural-validation-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}.md"
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_render_validation_report(runs), encoding="utf-8")
        return json.dumps({
            "status": "success",
            "path": str(target),
            "runs": len(runs),
            "latest_method": runs[0]["analysis_method"],
        })
    except Exception as exc:
        return json.dumps({"status": "error", "message": str(exc)})


def _restore_and_place_script(contract: dict, materials: dict[str, dict],
                              x_mm: float, y_mm: float, z_mm: float,
                              rotation_degrees: float, layer: str,
                              weld_mesh: bool = False, scene_cs: str = "") -> str:
    """C# run after a GLB import: optionally weld the meshes for clean Make2D,
    restore metadata, correct the colour drift, collapse duplicate materials,
    then place per the contract anchor. scene_cs (scene_document.placement_cs)
    tags the placed meshes as a scene item."""
    reference = scene_document.reference_cs("imported.Select(o => o.Id).ToList()", {
        "x_mm": x_mm, "y_mm": y_mm, "z_mm": z_mm, "rotation_degrees": rotation_degrees, "scale": 1.0})
    lib_rows = []
    for material_id, material in materials.items():
        r, g, b = (int(v) for v in material["base_color"])
        lib_rows.append(
            '{ "%s", new object[] { "%s", "%s", "%s", "%s", %d, %d, %d, %s, %s, %s } }'
            % (exchange.material_name(material_id), material_id, material["name"],
               material["category"], material["ue_material_slot"], r, g, b,
               repr(float(material["metallic"])), repr(float(material["roughness"])),
               repr(float(material["opacity"])))
        )
    anchor = contract["spatial"].get("anchor", "bottom_center")
    # Library GLBs hold numeric millimetres, but Rhino's glTF import reads metres.
    convention = (contract.get("passport") or {}).get("coordinate_convention") or {}
    glb_scale = 0.001 if convention.get("glb_numeric_units") == "mm" else 1.0
    passport_stamp = ""
    if contract.get("passport"):
        # C# verbatim string, so quotes/backslashes in provenance stay data.
        encoded = json.dumps(contract["passport"], ensure_ascii=True).replace('"', '""')
        passport_stamp = f'obj.Attributes.SetUserString("almond:passport", @"{encoded}");'
    return f"""
using System;
using System.Collections.Generic;
using System.Linq;
using Rhino;
using Rhino.Geometry;
using Rhino.DocObjects;
using Rhino.Display;

public class Script
{{
    // material name -> {{ id, name, category, ue_slot, r, g, b, metallic, roughness, opacity }}
    static readonly Dictionary<string, object[]> Lib = new Dictionary<string, object[]>
    {{
        {",\n        ".join(lib_rows) if lib_rows else ""}
    }};

    public static List<Guid> Run(RhinoDoc doc)
    {{
        var imported = new List<RhinoObject>();
        foreach (string s in new[] {{ {", ".join('"%s"' % g for g in contract["_imported_guids"])} }})
        {{
            var o = doc.Objects.FindId(new Guid(s));
            if (o != null) imported.Add(o);
        }}
        if (imported.Count == 0) return new List<Guid>();

        // 0. weld for drawings: texture seams split vertices and Make2D draws every
        //    split edge; drop UVs (Almond materials are untextured), merge, weld at 30 deg
        int verticesBefore = 0, verticesAfter = 0;
        if ({"true" if weld_mesh else "false"})
        {{
            var ids = imported.Select(o => o.Id).ToList();
            foreach (var o in imported)
            {{
                var m = o.Geometry as Mesh;
                if (m == null) continue;
                var w = m.DuplicateMesh();
                verticesBefore += w.Vertices.Count;
                w.TextureCoordinates.Clear();
                w.Vertices.CombineIdentical(true, true);
                w.Weld(RhinoMath.ToRadians(30));
                w.Faces.CullDegenerateFaces();
                w.Compact();
                w.Normals.ComputeNormals();
                verticesAfter += w.Vertices.Count;
                doc.Objects.Replace(o.Id, w);
            }}
            imported = ids.Select(id => doc.Objects.FindId(id)).Where(o => o != null).ToList();
        }}

        // 1. collapse duplicate materials: glTF import creates one per mesh
        var canonical = new Dictionary<string, int>();
        int deduped = 0;
        for (int i = 0; i < doc.Materials.Count; i++)
        {{
            var m = doc.Materials[i];
            if (m == null || m.IsDeleted || !Lib.ContainsKey(m.Name)) continue;
            if (!canonical.ContainsKey(m.Name)) canonical[m.Name] = i;
        }}
        // 2. restore canonical PBR values (glTF round trip shifts base colour)
        foreach (var kv in canonical)
        {{
            var spec = Lib[kv.Key];
            var mat = doc.Materials[kv.Value];
            mat.Name = kv.Key;
            mat.DiffuseColor = System.Drawing.Color.FromArgb((int)spec[4], (int)spec[5], (int)spec[6]);
            mat.Transparency = 1.0 - Convert.ToDouble(spec[9]);
            mat.ToPhysicallyBased();
            var pb = mat.PhysicallyBased;
            if (pb != null)
            {{
                pb.BaseColor = new Color4f((int)spec[4] / 255f, (int)spec[5] / 255f, (int)spec[6] / 255f, 1f);
                pb.Metallic = Convert.ToDouble(spec[7]);
                pb.Roughness = Convert.ToDouble(spec[8]);
                pb.Opacity = Convert.ToDouble(spec[9]);
            }}
            mat.CommitChanges();
        }}

        int layerIndex = doc.Layers.FindByFullPath("{layer}", -1);
        if (layerIndex < 0)
        {{
            var l = new Layer {{ Name = "{layer}" }};
            layerIndex = doc.Layers.Add(l);
        }}

        // 3. re-attach the metadata glTF dropped, keyed off the surviving name
        int stamped = 0;
        foreach (var obj in imported)
        {{
            var mat = doc.Materials[obj.Attributes.MaterialIndex];
            string matName = mat != null ? mat.Name : "";
            if (matName.Length > 0 && Lib.ContainsKey(matName))
            {{
                if (canonical.ContainsKey(matName) && obj.Attributes.MaterialIndex != canonical[matName])
                {{
                    obj.Attributes.MaterialIndex = canonical[matName];
                    deduped++;
                }}
                obj.Attributes.MaterialSource = ObjectMaterialSource.MaterialFromObject;
                var spec = Lib[matName];
                obj.Attributes.SetUserString("almond:material_id", (string)spec[0]);
                obj.Attributes.SetUserString("almond:material_name", (string)spec[1]);
                obj.Attributes.SetUserString("almond:material_category", (string)spec[2]);
                obj.Attributes.SetUserString("almond:ue_material_slot", (string)spec[3]);
                obj.Attributes.SetUserString("almond:base_color", spec[4] + "," + spec[5] + "," + spec[6]);
                obj.Attributes.SetUserString("almond:metallic", Convert.ToString(spec[7]));
                obj.Attributes.SetUserString("almond:roughness", Convert.ToString(spec[8]));
                obj.Attributes.SetUserString("almond:opacity", Convert.ToString(spec[9]));
                obj.Attributes.ObjectColor = System.Drawing.Color.FromArgb((int)spec[4], (int)spec[5], (int)spec[6]);
                obj.Attributes.ColorSource = ObjectColorSource.ColorFromObject;
                stamped++;
            }}
            obj.Attributes.SetUserString("almond:asset_id", "{contract['asset_id']}");
            obj.Attributes.SetUserString("almond:source_app", "{contract.get('source_app', 'unknown')}");
            {passport_stamp}
            obj.Attributes.LayerIndex = layerIndex;
            obj.CommitChanges();
        }}

        // 4. place per the contract anchor, in this document's units
        double toDoc = RhinoMath.UnitScale(UnitSystem.Millimeters, doc.ModelUnitSystem);
        var scale = Transform.Scale(Point3d.Origin, {glb_scale!r});
        var bb = BoundingBox.Empty;
        foreach (var o in imported) bb.Union(o.Geometry.GetBoundingBox(true));
        bb.Transform(scale);
        var anchorPt = new Point3d((bb.Min.X + bb.Max.X) / 2, (bb.Min.Y + bb.Max.Y) / 2,
            "{anchor}" == "center" ? (bb.Min.Z + bb.Max.Z) / 2 : bb.Min.Z);
        var target = new Point3d({x_mm} * toDoc, {y_mm} * toDoc, {z_mm} * toDoc);
        var xform = Transform.Translation(target - anchorPt);
        if (Math.Abs({rotation_degrees}) > 1e-9)
            xform = xform * Transform.Rotation(RhinoMath.ToRadians({rotation_degrees}), Vector3d.ZAxis, anchorPt);
        xform = xform * scale;
        foreach (var o in imported) doc.Objects.Transform(o.Id, xform, true);

        // a loose mesh keeps no transform of its own: leave what is needed to read it back
        {reference}
        {scene_cs}

        // 5. measure what actually landed, for the contract dimension check
        var after = BoundingBox.Empty;
        foreach (var o in imported)
        {{
            var refreshed = doc.Objects.FindId(o.Id);
            if (refreshed != null) after.Union(refreshed.Geometry.GetBoundingBox(true));
        }}
        double toMM = RhinoMath.UnitScale(doc.ModelUnitSystem, UnitSystem.Millimeters);
        RhinoApp.WriteLine(string.Format(
            "ALMOND_IMPORT stamped={{0}} deduped={{1}} w={{2:F1}} d={{3:F1}} h={{4:F1}}",
            stamped, deduped,
            (after.Max.X - after.Min.X) * toMM,
            (after.Max.Y - after.Min.Y) * toMM,
            (after.Max.Z - after.Min.Z) * toMM));
        System.IO.File.WriteAllText(
            @"{Path(tempfile.gettempdir()) / "almond_import_report.json"}",
            "{{\\"stamped\\":" + stamped + ",\\"deduped\\":" + deduped
            + ",\\"vertices_before\\":" + verticesBefore + ",\\"vertices_after\\":" + verticesAfter
            + ",\\"width\\":" + ((after.Max.X - after.Min.X) * toMM).ToString("F1")
            + ",\\"depth\\":" + ((after.Max.Y - after.Min.Y) * toMM).ToString("F1")
            + ",\\"height\\":" + ((after.Max.Z - after.Min.Z) * toMM).ToString("F1") + "}}");

        // 6. drop the layers the import created (e.g. <asset_id>_root) once
        //    the move has emptied them; children before parents
        var newLayers = new List<Layer>();
        foreach (string s in new string[] {{ {", ".join('"%s"' % g for g in contract.get("_imported_layer_ids", []))} }})
        {{
            int index = doc.Layers.FindId(new Guid(s))?.Index ?? -1;
            if (index >= 0 && index != layerIndex) newLayers.Add(doc.Layers[index]);
        }}
        var inUse = new ObjectEnumeratorSettings {{ HiddenObjects = true, LockedObjects = true, IncludeLights = true }};
        foreach (var l in newLayers.OrderByDescending(x => x.FullPath.Split(new[] {{ "::" }}, StringSplitOptions.None).Length))
        {{
            if (l.IsDeleted || l.GetChildren() != null) continue;
            inUse.LayerIndexFilter = l.Index;
            if (doc.Objects.GetObjectList(inUse).Any()) continue;
            doc.Layers.Delete(l.Index, true);
        }}

        doc.Views.Redraw();
        // ids are already known to the caller; a non-empty return makes
        // older bridges draw a scale dimension on the current layer
        return new List<Guid>();
    }}
}}
{scene_document.HELPER_CS}"""


@mcp.tool()
def export_asset_contract(
    guids: list[str],
    asset_id: str,
    name: str = "",
    output_dir: str = "",
) -> str:
    """
    Exports Rhino objects as a portable Almond asset: a GLB plus an asset
    contract (.almond.json) carrying what the file cannot.

    The contract records real dimensions in mm, the anchor and support plane,
    clearances, and the Almond material_id of every object - so another
    application (Blender, Unreal, another Rhino) can restore full meaning
    even though glTF drops per-object metadata. Pair with
    import_asset_contract on the receiving side.

    Args:
        guids: Rhino object GUIDs to export (from execute_rhino_script).
        asset_id: Stable id, e.g. "canopy-pavilion-01" (letters, digits, . _ -).
        name: Human-readable name; defaults to asset_id.
        output_dir: Destination folder. Default: <user data dir>/exchange.
    Returns:
        JSON with the glb path, contract path, and recorded dimensions.
    """
    if not guids:
        return json.dumps({"status": "error", "message": "At least one GUID is required."})
    try:
        target_dir = Path(output_dir) if output_dir else paths.user_data_dir() / "exchange"
        glb_path, contract_path = exchange.contract_paths(target_dir, asset_id)
    except Exception as exc:
        return json.dumps({"status": "error", "message": str(exc)})

    payload = json.dumps({
        "type": "export_glb",
        "guids": guids,
        "output_path": str(glb_path),
    }).encode("utf-8")
    try:
        result = json.loads(_send_and_receive(payload, timeout=90.0))
    except ConnectionRefusedError:
        return json.dumps({"status": "error", "message": "Rhino bridge is unavailable."})
    except Exception as exc:
        return json.dumps({"status": "error", "message": f"GLB export failed: {exc}"})
    if result.get("status") != "success":
        return json.dumps(result)

    bounds = result.get("bounds") or {}
    if not bounds:
        return json.dumps({"status": "error", "message": "Export returned no bounds."})
    # export_glb reports bounds in document units
    unit_scale = {"Millimeters": 1.0, "Centimeters": 10.0, "Meters": 1000.0,
                  "Inches": 25.4, "Feet": 304.8}.get(result.get("units", "Millimeters"), 1.0)
    bounds_mm = {
        "min": [float(v) * unit_scale for v in bounds["min"]],
        "max": [float(v) * unit_scale for v in bounds["max"]],
    }
    material_groups = _material_groups(guids)
    try:
        contract = exchange.build_contract(
            asset_id=asset_id,
            name=name or asset_id,
            glb_filename=glb_path.name,
            bounds_mm=bounds_mm,
            materials=material_groups,
            source_app="rhino",
            object_count=len(result.get("object_guids", guids)),
        )
    except ValueError as exc:
        return json.dumps({"status": "error", "message": str(exc)})
    contract_path.write_text(json.dumps(contract, indent=2), encoding="utf-8")
    return json.dumps({
        "status": "success",
        "asset_id": asset_id,
        "glb_path": str(glb_path),
        "contract_path": str(contract_path),
        "dimensions_mm": contract["dimensions_mm"],
        "materials": material_groups,
        "next_step": "Open this contract elsewhere with import_asset_contract, or "
                     "run get_blender_helper_script('import') to load it in Blender.",
    })


def _material_groups(guids: list[str]) -> list[dict]:
    """Ask Rhino which Almond material each object carries."""
    script = """
using System;
using System.Collections.Generic;
using System.IO;
using Rhino;

public class Script
{
    public static List<Guid> Run(RhinoDoc doc)
    {
        var rows = new List<string>();
        foreach (string s in new[] { %s })
        {
            var obj = doc.Objects.FindId(new Guid(s));
            if (obj == null) continue;
            string mid = obj.Attributes.GetUserString("almond:material_id");
            if (string.IsNullOrEmpty(mid))
            {
                var mat = doc.Materials[obj.Attributes.MaterialIndex];
                if (mat != null && mat.Name != null && mat.Name.StartsWith("ALMOND::"))
                    mid = mat.Name.Substring(8);
            }
            if (!string.IsNullOrEmpty(mid)) rows.Add(mid + "|" + s);
        }
        File.WriteAllLines(@"%s", rows);
        return new List<Guid>();
    }
}
""" % (", ".join('"%s"' % g for g in guids), Path(tempfile.gettempdir()) / "almond_matgroups.txt")
    try:
        _send_and_receive(json.dumps({"type": "execute", "script": script}).encode("utf-8"),
                          timeout=45.0)
        report = Path(tempfile.gettempdir()) / "almond_matgroups.txt"
        groups: dict[str, list[str]] = {}
        if report.is_file():
            for line in report.read_text(encoding="utf-8").splitlines():
                if "|" in line:
                    material_id, guid = line.split("|", 1)
                    groups.setdefault(material_id, []).append(guid)
        return [{"material_id": k, "objects": v} for k, v in sorted(groups.items())]
    except Exception:
        return []


@mcp.tool()
def import_asset_contract(
    contract_path: str,
    x_mm: float = 0,
    y_mm: float = 0,
    z_mm: float = 0,
    rotation_degrees: float = 0,
    layer: str = "ALMOND-EXCHANGE",
    weld_mesh: bool = False,
) -> str:
    """
    Imports an Almond asset contract (from Blender, Unreal, or another Rhino)
    into the open Rhino document, restoring everything the file format drops.

    Runs the full receive sequence: import the GLB, collapse the duplicate
    materials glTF creates, restore canonical PBR values from the Almond
    material library (glTF round trips shift base colours), re-attach the
    almond:* metadata keyed off the surviving material name, place the asset
    at the requested point using the contract's anchor, and verify the
    measured size against the contract's recorded dimensions.

    Args:
        contract_path: Path to a .almond.json contract file.
        x_mm, y_mm, z_mm: Placement point in millimetres (contract anchor).
        rotation_degrees: Rotation about world Z.
        layer: Destination layer, created if absent.
        weld_mesh: Weld meshes and drop texture coordinates so Make2D draws
            outlines instead of every texture seam. Off by default here because
            a foreign GLB may carry textures that need its UVs.
    Returns:
        JSON with counts restored/deduplicated and a dimension_check comparing
        what landed against the contract.
    """
    try:
        contract = exchange.load_contract(contract_path)
    except Exception as exc:
        return json.dumps({"status": "error", "message": str(exc)})
    return json.dumps(_receive_contract(contract, x_mm, y_mm, z_mm, rotation_degrees, layer,
                                        weld_mesh=weld_mesh))


def _read_guid_lines(path: Path) -> list[str]:
    """GUID strings a bridge script wrote one per line; [] if absent."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [line.strip() for line in lines if line.strip()]


def _receive_contract(contract: dict, x_mm: float, y_mm: float, z_mm: float,
                      rotation_degrees: float, layer: str, weld_mesh: bool = False, scene_cs: str = "") -> dict:
    """Import a loaded contract's GLB into Rhino, restore materials and
    metadata, place it per the contract anchor, and report the dimension
    check. Shared by import_asset_contract and place_generated_asset."""
    import_script = """
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Rhino;

public class Script
{
    public static List<Guid> Run(RhinoDoc doc)
    {
        var before = new HashSet<Guid>(doc.Objects.Select(o => o.Id));
        var layersBefore = new HashSet<Guid>(doc.Layers.Where(l => !l.IsDeleted).Select(l => l.Id));
        RhinoApp.RunScript("_-Import \\"%s\\" _Enter", false);
        var added = doc.Objects.Where(o => !before.Contains(o.Id)).Select(o => o.Id).ToList();
        var addedLayers = doc.Layers.Where(l => !l.IsDeleted && !layersBefore.Contains(l.Id))
            .Select(l => l.Id).ToList();
        File.WriteAllLines(@"%s", added.Select(g => g.ToString()));
        File.WriteAllLines(@"%s", addedLayers.Select(g => g.ToString()));
        // Ids travel in the files: a non-empty return makes older bridges
        // draw a scale dimension on the current layer.
        return new List<Guid>();
    }
}
"""
    # Python picks the paths, so both processes need not share one %TEMP%.
    stem = Path(tempfile.gettempdir()) / f"almond_import_{uuid.uuid4().hex}"
    objects_file = stem.with_suffix(".objects.txt")
    layers_file = stem.with_suffix(".layers.txt")
    try:
        # A PyPI install keeps the library under user_data_dir, which Rhino may not see (paths.rhino_readable)
        glb = str(paths.rhino_readable(contract["_resolved_file"]))
    except OSError as exc:
        return {"status": "error", "message": f"Cannot read the GLB: {exc}"}
    import_script = import_script % (glb.replace("\\", "\\\\"), objects_file, layers_file)
    try:
        result = json.loads(_send_and_receive(
            json.dumps({"type": "execute", "script": import_script}).encode("utf-8"),
            timeout=120.0))
    except ConnectionRefusedError:
        return {"status": "error", "message": "Rhino bridge is unavailable."}
    except Exception as exc:
        return {"status": "error", "message": f"Import failed: {exc}"}
    if result.get("status") != "success":
        return result
    imported = _read_guid_lines(objects_file)
    contract["_imported_layer_ids"] = _read_guid_lines(layers_file)
    for path in (objects_file, layers_file):
        path.unlink(missing_ok=True)
    if not imported:
        return {"status": "error",
                           "message": "Rhino imported no objects from the GLB."}

    contract["_imported_guids"] = imported
    needed = {row["material_id"] for row in contract.get("materials", [])}
    library = {mid: material_library.get(mid) for mid in needed}
    known = {mid: spec for mid, spec in library.items() if spec}
    unknown = sorted(mid for mid, spec in library.items() if not spec)

    script = _restore_and_place_script(contract, known, x_mm, y_mm, z_mm,
                                       rotation_degrees, layer, weld_mesh=weld_mesh, scene_cs=scene_cs)
    try:
        restore = json.loads(_send_and_receive(
            json.dumps({"type": "execute", "script": script}).encode("utf-8"),
            timeout=120.0))
    except Exception as exc:
        return {"status": "error",
                           "message": f"Imported, but restore/place failed: {exc}",
                           "imported_guids": imported}
    if restore.get("status") != "success":
        return {"status": "error", "message": restore.get("message", "restore failed"),
                           "imported_guids": imported}

    report_path = Path(tempfile.gettempdir()) / "almond_import_report.json"
    report = {}
    if report_path.is_file():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except ValueError:
            report = {}
    check = exchange.dimension_report(contract, report) if report else {"status": "unknown"}
    return {
        "status": "success",
        "asset_id": contract["asset_id"],
        "source_app": contract.get("source_app", "unknown"),
        "imported_count": len(imported),
        "metadata_restored": report.get("stamped", 0),
        "materials_deduplicated": report.get("deduped", 0),
        "unknown_material_ids": unknown,
        "dimension_check": check,
        "mesh_cleanup": ({"welded": True, "vertices_before": report.get("vertices_before"),
                          "vertices_after": report.get("vertices_after")} if weld_mesh else {"welded": False}),
        "layer": layer,
        "imported_guids": imported,
    }


@mcp.tool()
def place_generated_asset(
    asset_id: Annotated[str, Field(description="Library asset, e.g. gen-park-bench-1 (search_generated_assets).")],
    x_mm: Annotated[float, Field(description="World X of the asset's bottom centre.")] = 0,
    y_mm: Annotated[float, Field(description="World Y of the asset's bottom centre.")] = 0,
    z_mm: Annotated[float, Field(description="World Z of its underside.")] = 0,
    rotation_degrees: Annotated[float, Field(description="Rotation about world Z, counter-clockwise.")] = 0,
    layer: Annotated[str, Field(description="Layer for the meshes, created if absent.")] = "ALMOND-GEN",
    weld_mesh: Annotated[bool, Field(description="Weld the mesh and drop its unused texture coordinates, so Make2D draws "
                                                "outlines instead of texture seams. The shape is unchanged.")] = True,
    scene_id: Annotated[str, Field(description="Scene to register the item in, so validate_scene_layout checks it.")] = "",
    room_id: Annotated[str, Field(description="Room of that scene the item belongs to.")] = "",
    locked: Annotated[bool, Field(description="With scene_id: marks an item that should stay where it is.")] = False,
) -> str:
    """
    Places a generated-library asset in the open Rhino document at a point
    (anchor = bottom centre, mm). Restores its Almond material and almond:*
    metadata and checks the landed size against the contract. Use search_generated_assets to choose an asset_id. With a
    scene_id the item is registered in that scene and its document in the same
    step. For drawings, place_clean_block gives native, Make2D-clean
    geometry for the assets whose fitted plan passes its gates.
    """
    asset = generated_asset_indexer.get(asset_id)
    if not asset:
        return json.dumps({"status": "error",
                           "message": f"Unknown generated asset_id: {asset_id}"})
    values = [x_mm, y_mm, z_mm, rotation_degrees]
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in values):
        return json.dumps({"status": "error", "message": "Placement values must be finite numbers."})
    contract_rel = str(asset.get("contract_file") or "").strip()
    if not contract_rel:
        return json.dumps({"status": "error", "message": f"{asset_id} has no contract_file."})
    try:
        # First placement on a PyPI install downloads the GLB + contract (sha256-verified).
        contract_path = model_store.ensure_generated_files(asset, GENERATED_LIBRARY_DIR)["contract"]
        contract = exchange.load_contract(contract_path)
        scene = _placement_scene(scene_id.strip(), room_id.strip())
    except Exception as exc:
        return json.dumps({"status": "error", "message": str(exc)})
    scene_cs = ""
    if scene:
        row, entries = _new_row(scene, asset_id, room_id.strip(), locked, {
            "x_mm": x_mm, "y_mm": y_mm, "z_mm": z_mm, "rotation_degrees": rotation_degrees, "scale": 1.0})
        scene_cs = scene_document.placement_cs("imported.Select(o => o.Id).ToList()", scene["scene_id"], row, entries)
    result = _receive_contract(contract, x_mm, y_mm, z_mm, rotation_degrees, layer,
                               weld_mesh=weld_mesh, scene_cs=scene_cs)
    if result.get("status") == "success":
        result.update({
            "library_id": "generated_assets",
            "product": asset.get("product"),
            "dimensions_mm": asset.get("dimensions_mm"),
            "clearance_mm": (asset.get("spatial") or {}).get("clearance_mm"),
            "render_material_id": asset.get("render_material_id"),
            **(_register_placement(scene, row, result["imported_guids"]) if scene else {
                "next_step": "sync_scene adds this placement to the document's scene for validate_scene_layout "
                             "(or place with a scene_id)."}),
        })
    return json.dumps(result)


@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False})
def prepare_laser_cut(
    guids: Annotated[Guids, Field(description="Solids to prepare; default: the selection in Rhino.")] = None,
    material: Annotated[str, one_of(
        "What the sheet is (board: any). Names the files, and decides how curved walls are made: hinge cuts in plywood, mdf "
        "and basswood, bent as it is in card, else flagged.",
        "board", "plywood", "mdf", "basswood", "balsa", "acrylic", "greyboard", "cardboard", "foamboard", "card")] = "board",
    thickness_mm: Annotated[float, Field(ge=0.2, le=50, description="Real thickness of the sheet.")] = 3.0,
    scale: Annotated[float, Field(ge=0.01, le=10000, description=(
        "Scale denominator: 100 makes a 1:100 model of a building drawn at full size; 1: as drawn."))] = 1.0,
    sheet_width_mm: Annotated[float, Field(ge=20, le=10000, description="Sheet (laser bed) width.")] = 600.0,
    sheet_height_mm: Annotated[float, Field(ge=20, le=10000, description="Sheet (laser bed) height.")] = 300.0,
    spacing_mm: Annotated[float, Field(ge=0, le=100, description="Gap between parts.")] = 2.0,
    kerf_mm: Annotated[float, Field(ge=0, le=2, description=(
        "Laser kerf; outlines grow and openings shrink by half of it."))] = 0.0,
    materials: Annotated[list[dict] | None, Field(description=(
        'More materials in the same run, each on its own sheets: [{"type": "card", "thickness_mm": 1, "layers": ["Roof"], '
        '"guids": [...], "sheet_width_mm": 500, "sheet_height_mm": 300, "kerf_mm": 0.1, "name": "roof card"}]. A solid takes '
        "the one naming its guid or layer (full path, parent or name); type, sheet size, kerf_mm and name are optional."))] = None,
    max_layers: Annotated[int, Field(ge=1, le=200, description=(
        "Thickest board to laminate, in sheets; thicker solids are flagged."))] = 4,
    living_hinges: Annotated[bool, Field(description="Cut hinges into unrolled curved walls.")] = True,
    engrave_marks: Annotated[bool, Field(description="Score where other boards land.")] = True,
    assembly_preview: Annotated[bool, Field(description="Add a 3D copy of the cut boards beside the model.")] = True,
    add_to_rhino: AddToRhino = True,
    replace: ReplaceEarlier = True,
    output_dir: OutputDir = "",
    labels: Annotated[str, one_of(
        "engrave: on the LABEL layer; score: with the marks on SCORE.", "engrave", "score", "off")] = "engrave",
    label_format: Annotated[str, one_of(
        "level: L1-W03; type: W3; number: assembly order; auto: level if the model has storeys, else type.",
        "auto", "level", "type", "number")] = "auto",
    label_prefix: Annotated[str, Field(description='Before every label, up to 6 letters, digits, dots or dashes, e.g. "A-".')] = "",
    label_sheet_number: Annotated[bool, Field(description="Add the sheet number to labels (L1-W03/2).")] = False,
    rotation: Annotated[str, one_of(
        "free: parts turn to pack best; grain: they keep their direction along the sheet (plywood).", "free", "grain")] = "free",
    laser_power_w: Annotated[float, Field(ge=10, le=400, description="Laser tube power, for the suggested settings.")] = 60.0,
    colour_by: Annotated[str, one_of("Tint of the assembly, sheet maps and cut list.", "level", "material")] = "level",
) -> str:
    """
    Turns the selected Rhino solids into flat, labelled, nested laser-cut
    sheets, as DXF, SVG and curves in Rhino, with a printable cut list.
    Use it for physical models of buildings and furniture; no layer setup needed.

    Each pair of opposite parallel faces becomes a board in the real sheet
    thickness; thicker boards are laminated, butt joints trimmed so the parts
    fit, curved walls unrolled, parts numbered per storey and type (L1-S01 slab,
    W wall, R roof or ramp, C curved). "decisions" reports each choice, "flags"
    what could not be made and what to change: read the flags to the user.
    cut_list.html has the boards to buy, parts, sheet maps and sheet labels.

    Living hinges are a rule of thumb and the laser settings untested starting
    points for a test grid on an offcut: say so. Colours are LightBurn's: CUT red
    (through), SCORE blue, LABEL black, SHEET grey (not output), in Rhino on
    ALMOND-LASER::<material>::... layers. The model itself is not changed.
    """
    def execute(script: str, _what: str) -> dict:
        try:
            return json.loads(_send_and_receive(json.dumps(
                {"type": "execute", "script": script, "timeout_s": 300}).encode("utf-8"), timeout=330.0))
        except ConnectionRefusedError:
            return {"status": "error", "message": "Rhino bridge is unavailable."}

    reply = laser_cut.run(
        execute, guids=guids, material=material, thickness_mm=thickness_mm, scale=scale, sheet_width_mm=sheet_width_mm,
        sheet_height_mm=sheet_height_mm, spacing_mm=spacing_mm, kerf_mm=kerf_mm, materials=materials,
        max_layers=max_layers, living_hinges=living_hinges, engrave_marks=engrave_marks,
        assembly_preview=assembly_preview, add_to_rhino=add_to_rhino, replace=replace, output_dir=output_dir,
        labels=labels, label_format=label_format, label_prefix=label_prefix, label_sheet_number=label_sheet_number,
        rotation=rotation, laser_power_w=laser_power_w, colour_by=colour_by)
    if reply["status"] == "success":
        reply["next_step"] = ("Tell the user every flag and what to change. The DXF/SVG files are in millimetres: "
                              "CUT (red) is cut through, SCORE (blue) and LABEL (black) are light vector lines. "
                              "Point them to cut_list.html (print it; the last page has a label per sheet). The "
                              "laser settings are starting points for a test grid on an offcut, not tested "
                              "settings. Living hinges are a rule of thumb; cut one on an offcut first.")
    return json.dumps(reply)


@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False})
def prepare_3d_print(
    guids: Annotated[Guids, Field(description="Objects to print; default: the selection in Rhino.")] = None,
    printer: Annotated[str, one_of(
        "Bambu Lab build volume, or generic (220 x 220 x 250 mm).",
        "A1mini", "A1", "P1S", "X1C", "P2S", "H2S", "H2D", "generic")] = "A1",
    filament: Annotated[str, one_of("Filament type.", "PLA", "PETG", "ABS", "TPU")] = "PLA",
    layer_height_mm: Annotated[float, Field(ge=0.04, description=(
        "0.08 to 0.28 are the stock profiles of a 0.4 mm nozzle; at most 0.8 x nozzle_mm."))] = 0.2,
    wall_loops: Annotated[int, Field(ge=1, le=20, description="Walls around every layer.")] = 2,
    top_layers: Annotated[int | None, Field(ge=0, le=100, description=(
        "Solid layers on top; default: as the stock profiles (at least 1 mm)."))] = None,
    bottom_layers: Annotated[int | None, Field(ge=0, le=100, description=(
        "Solid layers below; default: as the stock profiles (3 at 0.2 mm)."))] = None,
    infill_percent: Annotated[float, Field(ge=0, le=100, description="Sparse infill density; 100: solid.")] = 15.0,
    infill_pattern: Annotated[str, one_of(
        "adaptive_cubic is denser near walls and under tops; lightning only holds up top surfaces (least filament).",
        "concentric", "rectilinear", "aligned_rectilinear", "grid", "line", "cubic", "adaptive_cubic", "triangles",
        "tri_hexagon", "gyroid", "honeycomb", "honeycomb_3d", "hilbert_curve", "archimedean_chords", "octagram_spiral",
        "cross_hatch", "lightning")] = "grid",
    supports: Annotated[str, one_of(
        "normal: a block under every overhang; buildplate: only where it can stand on the bed; tree: thin branches, less "
        "filament and less contact.", "off", "normal", "buildplate", "tree")] = "normal",
    support_angle: Annotated[float, Field(ge=0, le=89, description=(
        "Overhangs flatter than this get supports, degrees from horizontal."))] = 30.0,
    brim: Annotated[str, one_of("auto: when the part is tall for its footprint.", "auto", "on", "off")] = "auto",
    scale: Annotated[float, Field(ge=0.001, le=100000, description=(
        "Scale denominator: 100 prints a building drawn at full size at 1:100; 1: as drawn."))] = 1.0,
    nozzle_mm: Annotated[float, Field(ge=0.2, le=0.8, description="Nozzle diameter; line widths follow it.")] = 0.4,
    cost_per_kg: Annotated[float, Field(ge=0, le=100000, description="Filament price, to get a cost.")] = 0.0,
    toolpaths: Annotated[str, one_of(
        "Paths to draw in Rhino; auto: inner lines of a heavy print only on every Nth layer.", "auto", "all", "none")] = "auto",
    add_to_rhino: AddToRhino = True,
    replace: ReplaceEarlier = True,
    output_dir: OutputDir = "",
    gcode: Annotated[bool, Field(description=(
        "Also write EXPERIMENTAL, uncalibrated G-code for Marlin or Klipper printers, never Bambu. Only when the user asks, "
        "and pass on its warning."))] = False,
    gcode_flavour: Annotated[str, one_of("Printer firmware.", "marlin", "klipper")] = "marlin",
) -> str:
    """
    Slices the selected Rhino objects for an FDM 3D printer: a preview with
    layers, supports and tool paths, print time, filament, and STL and 3MF files.
    Takes solids, SubDs, meshes and blocks.

    The slicer is Almond's own, with the stock values of Bambu Studio's "0.20mm
    Standard" profile: time and filament are estimates, say so. To print, open
    the STL or 3MF in the printer's slicer; nothing is sent to a printer.

    Returns "time", "filament_use" (grams, metres, support, cost), "line_types",
    "decisions" and "flags" with what to change: open meshes, walls under two
    lines (0.84 mm at print size), overhangs without supports, objects with
    nothing under them, a model larger than the bed (with the scale that fits).
    Read the flags to the user.

    The preview stands beside the model on ALMOND-PRINT::PRINT, LAYER LINES,
    SUPPORT, BED and PATHS::<line type>; hide PRINT and LAYER LINES to see the
    paths inside. The Almond panel can play the print back. The model itself is
    not changed.
    """
    def execute(script: str, _what: str) -> dict:
        try:
            return json.loads(_send_and_receive(json.dumps(
                {"type": "execute", "script": script, "timeout_s": 300}).encode("utf-8"), timeout=330.0))
        except ConnectionRefusedError:
            return {"status": "error", "message": "Rhino bridge is unavailable."}

    reply = print_3d.run(
        execute, guids=guids, printer=printer, filament=filament, layer_height_mm=layer_height_mm,
        wall_loops=wall_loops, top_layers=top_layers, bottom_layers=bottom_layers, infill_percent=infill_percent,
        infill_pattern=infill_pattern, supports=supports, support_angle=support_angle, brim=brim, scale=scale,
        nozzle_mm=nozzle_mm, cost_per_kg=cost_per_kg, toolpaths=toolpaths, add_to_rhino=add_to_rhino,
        replace=replace, output_dir=output_dir, gcode=gcode, gcode_flavour=gcode_flavour)
    if reply["status"] == "success":
        reply["next_step"] = ("Tell the user every flag and what to change, and that the time and filament are "
                              "estimates from Almond's own slicer. To print, open the STL or 3MF in the printer's "
                              "slicer (Bambu Studio for a Bambu Lab printer)."
                              + (" The G-code is experimental and uncalibrated: say so, and that it is for Marlin or "
                                 "Klipper printers at the user's own risk." if gcode else ""))
    return json.dumps(reply)


class _NoCleanBlock(ValueError):
    """Why an asset cannot be placed as a clean block; ``details`` go into the tool's reply."""

    def __init__(self, message: str, **details):
        super().__init__(message)
        self.details = details


def _clean_block(asset: dict) -> tuple[dict, dict]:
    """(plan, contract) of an asset that can be placed as a native block; _NoCleanBlock says why it cannot."""
    asset_id = asset["asset_id"]
    library_root = Path(GENERATED_LIBRARY_DIR).resolve()
    plans = clean_blocks.load_library_plans(library_root)
    plan = plans.get("assets", {}).get(asset_id)
    if not plan or not plan.get("eligible"):
        raise _NoCleanBlock(
            f"{asset_id} has no clean-block plan that passes the gates"
            + (f": {plan.get('reason')}" if plan else ": none has been made for it yet."),
            eligible_asset_ids=plans.get("eligible", []),
            fallback=f"place_generated_asset(asset_id='{asset_id}') places the welded mesh.")
    try:
        # First use on a PyPI install downloads the GLB + contract (sha256-verified).
        contract = exchange.load_contract(model_store.ensure_generated_files(asset, library_root)["contract"])
        source = Path(contract["_resolved_file"]).read_bytes()
    except Exception as exc:
        raise _NoCleanBlock(str(exc)) from exc
    if hashlib.sha256(source).hexdigest() != plan.get("source_sha256"):
        raise _NoCleanBlock(f"The clean-block plan for {asset_id} was fitted to a different GLB; "
                            "rebuild it with python tools/build_clean_blocks.py.")
    return plan, contract


def _clean_block_material(contract: dict) -> tuple[str, dict | None]:
    material_id = next((row["material_id"] for row in contract.get("materials", []) if row.get("material_id")), "")
    return material_id, material_library.get(material_id) if material_id else None


def _fallback_warning(count: int) -> dict:
    return {"warning": f"{count} SubD part(s) could not be interpolated through their cage in this Rhino "
                       "and were built as plain SubD of the cage (slightly smaller than the fitted shape; "
                       "deviation_from_mesh_mm does not cover them)."} if count else {}


def _clean_block_arguments(plan: dict, contract: dict) -> dict:
    """What clean_blocks.placement_script needs about the asset, besides where it goes."""
    material_id, material = _clean_block_material(contract)
    return {
        "material": material, "material_name": exchange.material_name(material_id) if material else "",
        "passport": contract.get("passport"),
        "cage_path": str(paths.rhino_readable(Path(GENERATED_LIBRARY_DIR).resolve() / plan["cage_file"]))
        if plan.get("cage_file") else "",
    }


@mcp.tool()
def place_clean_block(
    asset_id: Annotated[str, Field(description="Library asset, e.g. gen-dining-table-rect-1.")],
    x_mm: Annotated[float, Field(description="World X of the asset's bottom centre.")] = 0,
    y_mm: Annotated[float, Field(description="World Y of the asset's bottom centre.")] = 0,
    z_mm: Annotated[float, Field(description="World Z of its underside.")] = 0,
    rotation_degrees: Annotated[float, Field(description="Rotation about world Z, counter-clockwise.")] = 0,
    layer: Annotated[str, Field(description="Layer for the block instance, created if absent.")] = "ALMOND-BLOCKS",
    scene_id: Annotated[str, Field(description="Scene to register the item in, so validate_scene_layout checks it.")] = "",
    room_id: Annotated[str, Field(description="Room of that scene the item belongs to.")] = "",
    locked: Annotated[bool, Field(description="With scene_id: marks an item that should stay where it is.")] = False,
) -> str:
    """
    Places a generated-library asset as a native Rhino block instead of its
    mesh. One closed box or cylinder polysurface per part (top, legs, rails,
    slats, carcass boards...), repeated parts as one nested block, parts on shared ALMOND-PARTS::<role>
    layers with lineweights, insertion point at the bottom centre, almond:*
    metadata and the passport on the instance. Make2D then gives a handful of
    clean lines instead of hundreds of mesh fragments.

    Only assets whose fitted plan passes the gates (p95 deviation <= 10 mm,
    max <= 25 mm from the source mesh) can be placed this way; the error lists
    the eligible ids. Others: use place_generated_asset (which welds the mesh).
    The block definition is reused when it is already in the document.
    With a scene_id the item is registered in that scene and its document in the
    same step.
    """
    asset = generated_asset_indexer.get(asset_id)
    if not asset:
        return json.dumps({"status": "error", "message": f"Unknown generated asset_id: {asset_id}"})
    values = [x_mm, y_mm, z_mm, rotation_degrees]
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in values):
        return json.dumps({"status": "error", "message": "Placement values must be finite numbers."})
    try:
        plan, contract = _clean_block(asset)
    except _NoCleanBlock as exc:
        return json.dumps({"status": "error", "message": str(exc), **exc.details})
    try:
        scene = _placement_scene(scene_id.strip(), room_id.strip())
    except (ValueError, scene_document.DocumentUnavailable) as exc:
        return json.dumps({"status": "error", "message": str(exc)})
    scene_cs = ""
    if scene:
        row, entries = _new_row(scene, asset_id, room_id.strip(), locked, {
            "x_mm": x_mm, "y_mm": y_mm, "z_mm": z_mm, "rotation_degrees": rotation_degrees, "scale": 1.0})
        scene_cs = scene_document.placement_cs("new[] { id }", scene["scene_id"], row, entries)
    report_path = Path(tempfile.gettempdir()) / "almond_clean_block_report.json"
    report_path.unlink(missing_ok=True)
    try:
        script = clean_blocks.placement_script(
            plan, x_mm=x_mm, y_mm=y_mm, z_mm=z_mm, rotation_degrees=rotation_degrees, layer=layer,
            report_path=str(report_path), scene_cs=scene_cs, **_clean_block_arguments(plan, contract))
        result = json.loads(_send_and_receive(
            json.dumps({"type": "execute", "script": script}).encode("utf-8"), timeout=120.0))
    except ConnectionRefusedError:
        return json.dumps({"status": "error", "message": "Rhino bridge is unavailable."})
    except Exception as exc:
        return json.dumps({"status": "error", "message": f"Clean block placement failed: {exc}"})
    if result.get("status") != "success":
        return json.dumps(result)
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return json.dumps({"status": "error", "message": "Rhino ran the block script but wrote no report."})
    return json.dumps({
        "status": "success",
        "asset_id": asset_id,
        "instance_guid": report.get("instance"),
        "block_definition": report.get("definition"),
        "definition_reused": report.get("reused"),
        "nested_definitions": report.get("nested_definitions"),
        **_fallback_warning(int(report.get("subd_interpolation_fallbacks") or 0)),
        "parts": sum(len(g["members"]) for g in plan["groups"]) + len(plan.get("subd_parts", [])),
        "strategy": plan.get("strategy"),
        "roles": plan.get("roles"),
        "deviation_from_mesh_mm": plan.get("deviation"),
        "material_id": _clean_block_material(contract)[0] or None,
        "dimension_check": exchange.dimension_report(contract, report),
        "layer": layer,
        "part_layers": f"{clean_blocks.PART_LAYER_ROOT}::<role>",
        **(_register_placement(scene, row, [report["instance"]]) if scene else {
            "next_step": "sync_scene adds this placement to the document's scene for validate_scene_layout (or "
                         "place with a scene_id); draw_clean_block for its plan and elevations."}),
    })


@mcp.tool()
def draw_clean_block(
    instance_id: str = "",
    asset_id: str = "",
    views: list[str] | None = None,
    scale: int = 20,
    x_mm: float | None = None,
    y_mm: float | None = None,
    replace: bool = True,
) -> str:
    """
    Draws a placed clean block (from place_clean_block) as architectural
    linework in the Rhino document: plan, front and side elevation in
    third-angle projection, true size, next to the block. It runs Make2D in
    the block's own frame (a rotated block still gets its front elevation),
    then cleans it the way a draughtsperson would: duplicate and overlapping
    lines removed, lines closer than 0.7 mm on paper at the chosen scale drawn
    once (ISO 128-20), and every curve on ALMOND-DRAW::PROFILE (outer
    profile), ::VISIBLE (other silhouettes) or ::DETAIL (inner edges), with
    plot weights for that scale set on each curve. Each view is one group
    with a title.

    The reply grades the drawing A / AA / AAA (docs/clean-block-drawing-
    standard.md) when plan, front and side are drawn: AAA and AA are usable
    as drawn, A needs manual cleanup. Takes about 25 s for a box block and
    3-10 minutes for one with fine SubD parts (most of it Make2D in Rhino).

    Args:
        instance_id: GUID of the block instance. If empty, the one selected
            clean block is drawn (of asset_id, if given), else the only
            clean block of asset_id in the document.
        asset_id: e.g. "gen-dining-chair-1", to find the instance.
        views: any of "plan", "front", "side", "back", "axon"; default plan,
            front, side.
        scale: drawing scale 1:N, one of 5, 10, 20, 25, 50, 100 (ISO 5455).
            Sets how far the linework is simplified and the plot weights.
        x_mm, y_mm: lower-left corner of the front elevation in model space;
            default 1 m right of the block.
        replace: delete this block's earlier drawing first.
    """
    views = list(views or block_drawing.GRADED_VIEWS)
    bad = [v for v in views if v not in block_drawing.ALL_VIEWS]
    if bad or not views or len(set(views)) != len(views):
        return json.dumps({"status": "error",
                           "message": f"views must be distinct and among {', '.join(block_drawing.ALL_VIEWS)}."})
    if scale not in block_drawing.SCALES:
        return json.dumps({"status": "error",
                           "message": f"scale must be one of {', '.join(map(str, block_drawing.SCALES))} (1:N)."})
    for value in (x_mm, y_mm):
        if value is not None and not (isinstance(value, (int, float)) and math.isfinite(value)):
            return json.dumps({"status": "error", "message": "x_mm and y_mm must be finite numbers."})
    if not instance_id.strip() and not asset_id.strip():
        instance_hint = "the selected clean block"
    else:
        instance_hint = instance_id.strip() or asset_id.strip()
    work = Path(tempfile.gettempdir()) / f"almond_block_drawing_{uuid.uuid4().hex[:12]}"
    export, bake_in, bake_report = (work.with_suffix(s) for s in (".make2d.json", ".bake.txt", ".bake.json"))
    try:
        try:
            script = block_drawing.make2d_script(str(export), instance_id=instance_id, asset_id=asset_id,
                                                 views=views)
            result = json.loads(_send_and_receive(json.dumps(
                {"type": "execute", "script": script, "timeout_s": 900}).encode("utf-8"), timeout=930.0))
        except ConnectionRefusedError:
            return json.dumps({"status": "error", "message": "Rhino bridge is unavailable."})
        except Exception as exc:
            return json.dumps({"status": "error", "message": f"Make2D of {instance_hint} failed: {exc}"})
        if result.get("status") != "success":
            return json.dumps({"status": "error", "message": result.get("message") or "Make2D failed.",
                               "hint": "place_clean_block places a block; pass its instance_guid."})
        try:
            data = block_drawing.load(export)
        except (OSError, ValueError, KeyError):
            return json.dumps({"status": "error", "message": "Rhino ran Make2D but wrote no linework."})
        drawn = {name: block_drawing.clean(data["views"].get(name, []), scale) for name in views}
        if not any(drawn.values()):
            return json.dumps({"status": "error", "message": "Make2D found no visible lines."})
        grade = None
        if all(name in drawn for name in block_drawing.GRADED_VIEWS):
            asset = generated_asset_indexer.get(data["asset"]) or {}
            plan = clean_blocks.load_library_plans(Path(GENERATED_LIBRARY_DIR)).get("assets", {}).get(data["asset"], {})
            grade = block_drawing.summary(block_drawing.grade(
                data, asset.get("passport") or {}, plan, scale=scale, drawn=drawn))
        bbox = data["bbox_mm"]
        origin = (float(x_mm) if x_mm is not None else bbox[3] + 1000.0,
                  float(y_mm) if y_mm is not None else bbox[1])
        curves, labels, boxes = block_drawing.layout(drawn, scale, origin)
        block_drawing.write_bake_file(bake_in, curves, labels, scale)
        try:
            script = block_drawing.bake_script(str(bake_in), str(bake_report), data["instance"], data["asset"],
                                               scale, z_mm=bbox[2], replace=replace)
            result = json.loads(_send_and_receive(json.dumps(
                {"type": "execute", "script": script, "timeout_s": 120}).encode("utf-8"), timeout=150.0))
        except Exception as exc:
            return json.dumps({"status": "error", "message": f"Adding the drawing to Rhino failed: {exc}"})
        if result.get("status") != "success":
            return json.dumps({"status": "error", "message": result.get("message") or "Adding the drawing failed."})
        try:
            baked = json.loads(bake_report.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            baked = {}
    finally:
        for path in (export, bake_in, bake_report):
            path.unlink(missing_ok=True)
    counts = {name: {layer: sum(1 for c in drawn[name] if c[0] == layer) for layer in block_drawing.DRAWING_LAYERS}
              for name in drawn}
    return json.dumps({
        "status": "success",
        "asset_id": data["asset"],
        "instance_id": data["instance"],
        "scale": f"1:{scale}",
        "views": {name: {"box_mm": boxes.get(name), "curves": counts[name]} for name in drawn},
        "grade": grade,
        "curves_added": baked.get("curves"),
        "titles_added": baked.get("texts"),
        "replaced_objects": baked.get("replaced"),
        "layers": [f"{block_drawing.LAYER_ROOT}::{layer}" for layer in (*block_drawing.DRAWING_LAYERS, "ANNOTATION")],
        "plot_weights_mm": block_drawing.PLOT_WEIGHTS[scale],
        "next_step": f"Show the drawing on a layout in a detail at 1:{scale} (plot weights are set per curve). "
                     "Objects carry almond:drawing_of = the instance id.",
    })


@mcp.tool(annotations=READ_ONLY)
def get_blender_helper_script(action: str, asset_id: str = "", name: str = "",
                              output_dir: str = "", material_id: str = "",
                              object_names: list[str] | None = None) -> str:
    """
    Returns Python to run inside Blender (via blender-mcp's execute_code) so
    Blender participates in the Almond workflow without a dedicated bridge.

    Actions:
        "export"    - export the current Blender selection as an Almond asset
                      contract + GLB (measured from evaluated mesh data,
                      because Blender inflates curve bounding boxes).
        "materials" - create Almond library materials in Blender (sRGB values
                      converted to linear) and assign them to named objects,
                      tagging both with almond:* properties.

    Args:
        action: "export" or "materials".
        asset_id, name, output_dir: for "export" (output_dir defaults to the
            Almond exchange folder).
        material_id, object_names: for "materials".
    Returns:
        JSON with a "script" field to pass to Blender's execute_code.
    """
    action = action.strip().lower()
    if action == "export":
        if not asset_id:
            return json.dumps({"status": "error", "message": "asset_id is required for export."})
        target = output_dir or str(paths.user_data_dir() / "exchange")
        return json.dumps({
            "status": "success",
            "action": "export",
            "script": exchange.blender_export_script(asset_id, name or asset_id, target),
            "note": "Run in Blender, then call import_asset_contract with the printed path.",
        })
    if action == "materials":
        material = material_library.get(material_id)
        if not material:
            return json.dumps({"status": "error",
                               "message": f"Unknown material_id: {material_id}. Call list_materials."})
        if not object_names:
            return json.dumps({"status": "error", "message": "object_names is required."})
        script = exchange.blender_material_script(
            [material], [{"material_id": material_id, "objects": object_names}])
        return json.dumps({"status": "success", "action": "materials", "script": script})
    return json.dumps({"status": "error", "message": 'action must be "export" or "materials".'})


@mcp.tool(annotations=READ_ONLY)
def list_capsules(capability: str = "", audited_only: bool = False) -> str:
    """
    Lists Grasshopper capsules: GH definitions with a typed, audited input/output
    contract that can be executed via run_gh_definition.

    Call this FIRST to discover what capsules exist before calling run_gh_definition.
    Each entry is a compact card with capsule_id, capability, structure_type,
    audited flag, and the reserved ALMOND_IN_* / ALMOND_OUT_* port names. Only
    capsules with audited=true can actually run; audited=false capsules are
    retrieval context only (read them with get_grasshopper_example instead).

    Args:
        capability: Optional filter: "analyze", "generate", "form_find", or "aggregate".
        audited_only: When true, list only capsules that run_gh_definition will accept.
    Returns:
        JSON with total and a list of compact capsule cards.
    """
    page = retrieval_store.search_capsules(
        capability=capability,
        audited_only=audited_only,
        limit=50,
    )
    return json.dumps({
        "capsule_library_dir": CAPSULE_LIBRARY_DIR,
        **page,
    })


@mcp.tool()
def run_gh_definition(
    capsule_id: str,
    inputs: dict,
    seed: int | None = None,
    timeout_s: float = 60.0,
) -> str:
    """
    Runs an audited Grasshopper capsule (GH definition + typed contract) through
    the Rhino bridge and returns its declared outputs.

    Workflow: call list_capsules() first to pick a capsule_id and see its input/
    output port names. Create any geometry with execute_rhino_script, then pass
    the returned GUIDs here. Inputs are validated client-side against the capsule
    manifest before anything is sent to Rhino, so errors from this tool name the
    exact port at fault.

    Input value forms (keyed by the exact ALMOND_IN_* port name):
      - Geometry ports (point/curve/mesh/brep and their [] list forms):
        {"guids": ["<rhino-object-guid>", ...]} referencing objects already in
        the Rhino document.
      - number / integer / string / bool ports: the raw JSON value.
      - number[] / integer[] / string[] ports: a flat JSON list.
    Units are declared per port in the manifest — supply values in those units;
    nothing is guessed or auto-converted client-side. Optional inputs may be
    omitted; the capsule's declared defaults then apply inside the definition.

    Only audited capsules run. audited=false means the GHX has no verified
    ALMOND_IN_*/ALMOND_OUT_* harness params yet; this tool refuses it
    (see capsules/AUTHORING.md for how to harness one).

    The response's "outputs" object is keyed by ALMOND_OUT_* names; interpret
    each value using the manifest's semantics field (e.g. max_nodal_displacement,
    per_element_utilization) and declared units. The response also carries
    analysis_method (api|template|rule_based), confidence (high|medium|low),
    warnings, and baked_guids — report method and confidence honestly;
    rule_based/low means an estimate, not FEA.

    Args:
        capsule_id: Stable capsule identifier from list_capsules (e.g. "karamba_beam_v1").
        inputs: Object mapping ALMOND_IN_* port names to values (forms above).
        seed: Optional integer seed for stochastic definitions; omit for deterministic ones.
        timeout_s: Solver budget in seconds (default 60, max 600).
    Returns:
        JSON with status, capsule_id, outputs, baked_guids, analysis_method,
        confidence, warnings, and error — or a validation error naming the
        offending input and the valid port names.
    """
    manifest = retrieval_store.get_capsule(capsule_id)
    if not manifest:
        listing = retrieval_store.search_capsules(limit=50)
        return json.dumps({
            "status": "error",
            "message": f"Unknown capsule_id: {capsule_id}. Use list_capsules() to discover capsules.",
            "available_capsules": [
                capsule["capsule_id"] for capsule in listing["capsules"]
            ],
        })

    if not manifest.get("audited"):
        audit_note = (manifest.get("audit") or {}).get("note") or ""
        return json.dumps({
            "status": "error",
            "message": (
                f"Capsule '{capsule_id}' is not audited: its definition has no verified "
                "ALMOND_IN_*/ALMOND_OUT_* harness params, so run_gh_definition refuses to "
                "execute it. It remains available as retrieval context (get_grasshopper_example). "
                "See capsules/AUTHORING.md for how to harness and audit the definition."
                + (f" Audit note: {audit_note}" if audit_note else "")
            ),
        })

    if not isinstance(inputs, dict):
        return json.dumps({
            "status": "error",
            "message": "inputs must be an object keyed by ALMOND_IN_* port names.",
        })

    ports = {
        port["name"]: port
        for port in manifest.get("inputs", [])
        if isinstance(port, dict) and isinstance(port.get("name"), str)
    }
    valid_names = sorted(ports)

    unknown = sorted(set(inputs) - set(ports))
    if unknown:
        return json.dumps({
            "status": "error",
            "message": f"Unknown input name(s) for '{capsule_id}': {', '.join(unknown)}.",
            "valid_inputs": valid_names,
        })

    missing = sorted(
        name for name, port in ports.items()
        if port.get("required", True) and name not in inputs
    )
    if missing:
        return json.dumps({
            "status": "error",
            "message": f"Missing required input(s) for '{capsule_id}': {', '.join(missing)}.",
            "valid_inputs": valid_names,
        })

    problems = []
    for name in sorted(inputs):
        problem = _capsule_input_error(ports[name], inputs[name])
        if problem:
            problems.append(problem)
    if problems:
        return json.dumps({
            "status": "error",
            "message": "Input validation failed: " + " ".join(problems),
            "valid_inputs": valid_names,
        })

    if not (isinstance(timeout_s, (int, float)) and not isinstance(timeout_s, bool)
            and timeout_s == timeout_s and 0 < timeout_s <= 600):
        return json.dumps({
            "status": "error",
            "message": "timeout_s must be a number between 0 (exclusive) and 600 seconds.",
        })

    manifest_path = manifest.get("_manifest_path") or os.path.join(
        CAPSULE_LIBRARY_DIR, f"{capsule_id}.capsule.json"
    )

    payload = json.dumps({
        "type": "run_definition",
        "capsule_id": capsule_id,
        "manifest_path": manifest_path,
        "inputs": inputs,
        "seed": seed,
        "timeout_s": timeout_s,
    }).encode("utf-8")

    try:
        # Socket budget exceeds the solver budget so the bridge can report its
        # own timeout as structured JSON instead of a dead connection.
        return _send_and_receive(payload, timeout=float(timeout_s) + 15.0)
    except socket.timeout:
        return json.dumps({
            "status": "error",
            "message": f"Capsule '{capsule_id}' timed out (>{timeout_s}s solver budget).",
        })
    except ConnectionRefusedError:
        return json.dumps({
            "status": "error",
            "message": "Connection refused. Is the RhinoAlmondBridge plugin loaded in Rhino?",
        })
    except Exception as e:
        return json.dumps({"status": "error", "message": f"Bridge error: {e}"})


def _publish_objects(
    guids: list[str],
    asset_name: str,
    asset_id: str,
    body_type: str,
    collider: str,
    preserve_scale: bool,
    mass: float,
) -> str:
    """
    Exports specific Rhino objects as one GLB and publishes them to Chestnut.

    asset_id is the stable link: reusing it updates the asset without changing placements that already
    reference it; empty derives one from the Rhino document and GUIDs. body_type is static, dynamic or
    kinematic, collider box, convex, compound or trimesh (Chestnut falls back to a box where needed).
    """
    if not guids:
        return json.dumps({"status": "error", "message": "At least one Rhino object GUID is required."})
    if not asset_name.strip():
        return json.dumps({"status": "error", "message": "asset_name is required."})

    body_type = body_type.lower()
    collider = collider.lower()
    if body_type not in {"static", "dynamic", "kinematic"}:
        return json.dumps({"status": "error", "message": "body_type must be static, dynamic, or kinematic."})
    if collider not in {"box", "convex", "compound", "trimesh"}:
        return json.dumps({"status": "error", "message": "collider must be box, convex, compound, or trimesh."})
    if mass < 0:
        return json.dumps({"status": "error", "message": "mass cannot be negative."})

    output_path = os.path.join(tempfile.gettempdir(), f"almond_{uuid.uuid4().hex}.glb")
    payload = json.dumps({
        "type": "export_glb",
        "guids": guids,
        "output_path": output_path,
    }).encode("utf-8")

    try:
        export_result = json.loads(_send_and_receive(payload, timeout=90.0))
        if export_result.get("status") != "success":
            return json.dumps(export_result)

        source_key = "|".join([
            export_result.get("document_path", ""),
            *sorted(export_result.get("object_guids", guids)),
        ])
        source_hash = hashlib.sha256(source_key.encode("utf-8")).hexdigest()[:12]
        stable_id = asset_id.strip() or f"{_slug(asset_name)}-{source_hash}"
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", stable_id):
            return json.dumps({
                "status": "error",
                "message": "asset_id must contain only letters, numbers, dot, underscore, or hyphen (max 80).",
            })

        metadata = {
            "assetId": stable_id,
            "name": asset_name.strip(),
            "preserveScale": preserve_scale,
            "bodyType": body_type,
            "collider": collider,
            "mass": 0.0 if body_type == "static" else (mass or 1.0),
            "units": export_result.get("units", "Unknown"),
            "axisConvention": "glTF Y-up",
            "source": {
                "application": "Rhino",
                "documentPath": export_result.get("document_path", ""),
                "documentSerial": export_result.get("document_serial"),
                "objectGuids": export_result.get("object_guids", guids),
                "sourceId": f"rhino:{source_hash}",
            },
            "bounds": export_result.get("bounds"),
        }
        chestnut_result = _post_multipart(
            f"{CHESTNUT_URL}/api/props/upsert",
            {"metadata": json.dumps(metadata)},
            output_path,
        )
        if not chestnut_result.get("success"):
            return json.dumps({"status": "error", "message": chestnut_result.get("error", "Chestnut rejected asset.")})
        return json.dumps({
            "status": "success",
            "chestnut_url": CHESTNUT_URL,
            **chestnut_result,
        })
    except ConnectionRefusedError:
        return json.dumps({"status": "error", "message": "Rhino bridge is unavailable. Start RhinoAlmondBridge first."})
    except socket.timeout:
        return json.dumps({"status": "error", "message": "Rhino GLB export timed out."})
    except Exception as exc:
        return json.dumps({
            "status": "error",
            "chestnut_url": CHESTNUT_URL,
            "message": str(exc),
        })
    finally:
        try:
            if os.path.exists(output_path):
                os.remove(output_path)
        except OSError:
            pass


CHESTNUT_BEHAVIORS = {
    "architecture": {"body_type": "static", "mass": 0.0},
    "object": {"body_type": "dynamic", "mass": 1.0},
    "animated": {"body_type": "kinematic", "mass": 0.0},
}


@mcp.tool()
def publish_to_chestnut(
    guids: Annotated[list[str], Field(description="Rhino object GUIDs; nothing else in the document is exported")],
    asset_name: Annotated[str, Field(description="Name shown in Chestnut")],
    behavior: Annotated[str, Field(description="architecture (fixed), object (movable, falls), animated (moved by a "
                                               "script), or auto")] = "auto",
    asset_id: Annotated[str, Field(description="Stable link ID; reuse it to update an asset already published")] = "",
    collider: Annotated[str, Field(description="box, convex, compound or trimesh")] = "box",
    preserve_scale: Annotated[bool, Field(description="Keep real-world size; false makes a one-metre prop")] = True,
    mass: Annotated[float, Field(description="kg; 0 = the behavior's own (a fixed object has none)")] = 0.0,
) -> str:
    """
    Publishes Rhino objects to Chestnut as one GLB, when the user asks to publish or share there.

    With behavior="auto" it guesses fixed or movable from the words in asset_name (a heuristic); the reply says what it
    chose and why, so set behavior when that is wrong. Returns the Chestnut asset ID and URL.
    """
    behavior = behavior.lower().strip()
    basis = "given"
    if behavior == "auto":
        architecture_words = {
            "architecture", "building", "pavilion", "house", "wall", "floor",
            "roof", "terrain", "landscape", "bridge", "structure", "room",
            "facade", "tower", "canopy", "shell", "frame",
        }
        found = sorted(set(re.findall(r"[a-z]+", asset_name.lower())) & architecture_words)
        behavior = "architecture" if found else "object"
        basis = "heuristic: " + (f"asset_name contains {', '.join(found)}" if found
                                 else "no architecture word in asset_name")
    if behavior not in CHESTNUT_BEHAVIORS:
        return json.dumps({
            "status": "error",
            "message": "behavior must be auto, architecture, object, or animated.",
        })
    preset = CHESTNUT_BEHAVIORS[behavior]
    reply = json.loads(_publish_objects(
        guids=guids,
        asset_name=asset_name,
        asset_id=asset_id,
        body_type=preset["body_type"],
        collider=collider,
        preserve_scale=preserve_scale,
        mass=mass or preset["mass"],
    ))
    if reply.get("status") == "success":
        reply.update(behavior=behavior, behavior_basis=basis)
    return json.dumps(reply)


@mcp.resource("almond://repository/{asset_id}")
def repository_asset_resource(asset_id: str) -> str:
    """Unified object metadata, source evidence, representations and local files."""
    from almond_mcp.asset_repository import AssetRepository
    repository = AssetRepository()
    record = repository.records.get(asset_id)
    if not record:
        raise ValueError("Unknown repository asset ID")
    if record["kind"] == "model" and not record.get("local", True):
        try:  # local_files promises paths on disk: fetch the model + contract now
            repository.ensure(record["model"])
        except OSError as exc:
            record["download_error"] = str(exc)
    # HTTP URLs are relative to `almond-mcp library`; provide resolved locations
    # for MCP clients that do not have a browser server running.
    urls = {record["model"], record["preview"], record["contract"], record.get("generation_image")}
    if record["drawing"]:
        urls.add(record["drawing"]["record"])
        for view in record["drawing"]["views"]:
            urls.update([view["svg"], view["dxf"]])
        urls.update(sheet["svg"] for sheet in record["drawing"]["sheets"])
    record["local_files"] = {url: str(repository.files[url][1]) for url in urls
                             if url in repository.files and repository.files[url][1].is_file()}
    record["local"] = all(repository.files[u][1].is_file() for u in (record["model"], record["contract"])
                          if u in repository.files)
    return json.dumps(record)


from almond_mcp import environment_tools  # noqa: E402  (registers after _send_and_receive exists)

# The sender resolves _send_and_receive at call time, so tests can monkeypatch it on this module.
globals().update(environment_tools.register(mcp, lambda payload, timeout=60.0: _send_and_receive(payload, timeout)))

from almond_mcp import old_tools  # noqa: E402  (its tools call the current ones above)

globals().update(old_tools.register(mcp, globals()))


if __name__ == "__main__":
    mcp.run()

