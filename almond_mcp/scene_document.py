"""The scene as the open Rhino document holds it, and the plan that makes the ledger match.

The document is the source of truth; the ledger (retrieval_store) is an index that can be rebuilt from it.
Each step can be used alone (format and rules: docs/scene-sync.md):

    document = read_document(send, guids)                                       # read-only, physical mm
    plan = plan_sync(store.scene_state(scene_id), document, store.get_asset)    # compares, changes nothing
    store.validate_scene(scene_id, plan=plan)                                   # check the layout as drawn, unsaved
    store.apply_document_plan(plan)                                             # or save it, with a revision record

``send(payload_bytes, timeout=seconds) -> str`` is the bridge transport (server._send_and_receive).
stamp_script() writes tags and the scene record back, through the bridge's execute request; edit_script() also
moves, removes and places items (scene_edit.py decides what).
"""
from __future__ import annotations

import hashlib
import json
import math
import uuid
from pathlib import PureWindowsPath
from typing import Any, Callable

import numpy as np

from . import scene_audit

SCHEMA = 1
RECORD = "almond:scene:"        # document user text: almond:scene:<scene_id>\<entry>
NONE = "none"                   # a tag known to be empty (a missing tag means: written before 0.9)
POSE_REF = "pose_ref"
TAGS = ("scene_id", "instance_id", "room_id", "locked", "instance_guid", POSE_REF,
        "asset_id", "asset_type", "part_role", "drawing_of")
ROOM_OBJECTS = "room_objects"   # metadata source of a room that exists only as tagged Rhino objects

POSITION_MM = 0.5               # smaller differences are round-off, as retrieval_store.SCENE_TOLERANCE_MM
ROTATION_DEG = 0.01
SCALE = 1e-4
BOUNDS_MM = 1.0
LINK_MM = 10.0                  # an untagged object this close to a planned item of the same asset is that item

Send = Callable[..., str]
GetAsset = Callable[[str], "dict | None"]


class DocumentUnavailable(RuntimeError):
    """The open document could not be read; the message says why in plain words."""


# -- reading ---------------------------------------------------------------------------------------

def _ask(send: Send, request: dict, timeout: float) -> dict:
    try:
        reply = json.loads(send(json.dumps(request).encode("utf-8"), timeout=timeout))
    except ConnectionRefusedError as exc:
        raise DocumentUnavailable("Rhino is not running, or the Almond bridge is not loaded in it") from exc
    except TimeoutError as exc:
        raise DocumentUnavailable("Rhino did not answer in time (it may be busy)") from exc
    except (OSError, ValueError) as exc:
        raise DocumentUnavailable(f"the bridge reply could not be read ({exc})") from exc
    if not isinstance(reply, dict):
        raise DocumentUnavailable("the bridge sent an unexpected reply")
    if reply.get("code") == "unauthorized":
        raise DocumentUnavailable(str(reply.get("message")))
    return reply


def _tags(metadata: dict[str, str] | None) -> dict[str, str]:
    """Almond user text under one spelling: ``almond:asset_id``, ``almond.asset_id`` and ``Almond.AssetId`` are
    all ``asset_id``. The colon style wins when an object carries both."""
    names = {name.replace("_", ""): name for name in TAGS}
    found: dict[str, tuple[bool, str]] = {}
    for key, value in (metadata or {}).items():
        if key[:6].lower() != "almond" or key[6:7] not in (":", ".") or not str(value).strip():
            continue
        name = names.get(key[7:].replace("_", "").lower())
        colon = key[6] == ":"
        if name and (name not in found or colon > found[name][0]):
            found[name] = (colon, str(value).strip())
    return {name: value for name, (_, value) in found.items()}


def as_guid(value: Any) -> str:
    """A Rhino object id as the bridge writes it, '' when this is not one."""
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return ""


def _object(raw: dict) -> dict:
    return {
        "id": as_guid(raw["id"]), "kind": raw.get("kind", ""), "bounds_mm": [float(v) for v in raw["bounds_mm"]],
        "transform": raw.get("transform"), "tags": _tags(raw.get("metadata")),
        "ref_points_mm": raw.get("ref_points_mm"), "visible": raw.get("visible", True),
        "locked": raw.get("locked", False),
    }


def _records(entries: dict[str, str]) -> dict[str, dict[str, str]]:
    """{scene_id: {entry: text}} from document user text."""
    scenes: dict[str, dict[str, str]] = {}
    for key, value in entries.items():
        scene_id, _, entry = key[len(RECORD):].partition("\\")
        if key.startswith(RECORD) and scene_id and entry:
            scenes.setdefault(scene_id, {})[entry] = value
    return scenes


def same_content(a: dict, b: dict) -> bool:
    """Whether two readings of a document show the same Almond objects, tags and scene records."""
    def content(document: dict) -> tuple:
        return document["document_key"], document["scenes"], {o["id"]: o["tags"] for o in document["objects"]}

    def near(x, y) -> bool:
        return x is y if x is None or y is None else np.allclose(x, y, rtol=0, atol=1e-3)

    there = {o["id"]: o for o in b["objects"]}
    return content(a) == content(b) and all(near(o[k], there[o["id"]][k]) for o in a["objects"]
                                            for k in ("bounds_mm", "transform", "ref_points_mm"))


def read_document(send: Send, guids=(), timeout: float = 60.0) -> dict:
    """The open document's Almond scene data. Read-only; raises DocumentUnavailable with a plain reason.

    ``guids`` are Rhino objects to include although they may carry no Almond tag (the ledger's own links).
    Bridges from 0.9 answer one ``scene_state`` request. Older ones are read with ``asset_placements`` and
    ``scene_inventory``: placed objects are complete, but the scene record and room objects cannot be seen
    (``reads_scene_record`` is False).
    """
    ids = sorted({g for g in map(as_guid, guids) if g})
    reply = _ask(send, {"type": "scene_state", "guids": ids}, timeout)
    if reply.get("status") == "ok" and reply.get("schema") == SCHEMA:
        return {
            "document_key": reply["document_key"], "name": reply["document_name"], "units": reply["units"],
            "objects": [_object(o) for o in reply["objects"]], "room_objects": reply["room_objects"],
            "scenes": _records(reply["record"]), "nested_instance_ids": set(reply["nested_instance_ids"]),
            "unreadable": reply["unreadable_ids"], "reads_scene_record": True,
        }
    if reply.get("code") == "scene_state":
        raise DocumentUnavailable(str(reply.get("message")))
    return _read_older_bridge(send, ids, timeout)


def _read_older_bridge(send: Send, ids: list[str], timeout: float) -> dict:
    update = "this almondbridge version cannot list placed objects; update almondbridge and restart Rhino"
    placed = _ask(send, {"type": "asset_placements", "include_hidden": True}, timeout)
    if placed.get("status") != "ok" or not isinstance(placed.get("placements"), list):
        raise DocumentUnavailable(update)
    ids = list(dict.fromkeys([*(as_guid(p["id"]) for p in placed["placements"]), *ids]))
    ids = ids or [str(uuid.uuid4())]            # nothing placed: an unknown id still returns the document's identity
    objects, key, units = [], None, ""
    for start in range(0, len(ids), scene_audit.MAX_OBJECTS):
        reply = _ask(send, {"type": "scene_inventory", "guids": ids[start:start + scene_audit.MAX_OBJECTS]}, timeout)
        if reply.get("status") != "ok":
            message = str(reply.get("message") or "")
            raise DocumentUnavailable(update if "nknown request" in message or not message else message)
        try:
            scene_audit.validate_inventory(reply)
        except ValueError as exc:
            raise DocumentUnavailable(str(exc)) from exc
        if key not in (None, reply["document_key"]):
            raise DocumentUnavailable("another document was opened while this one was being read")
        key, units = reply["document_key"], reply["units"]
        objects += [_object(o) for o in reply["objects"]]
    name = PureWindowsPath(key[5:]).name if key.startswith("file:") else "unsaved document"
    return {"document_key": key, "name": name, "units": units, "objects": objects, "room_objects": [], "scenes": {},
            "nested_instance_ids": set(), "unreadable": [], "reads_scene_record": False}


# -- where a placed object is ----------------------------------------------------------------------

def _local_box(asset: dict) -> list[float]:
    size = asset.get("dimensions_mm") or {}
    w, d, h = (float(size.get(k) or 0) for k in ("width", "depth", "height"))
    box = (asset.get("spatial") or {}).get("local_aabb") or {}
    return [*map(float, box.get("min", [-w / 2, -d / 2, 0])), *map(float, box.get("max", [w / 2, d / 2, h]))]


def _size(box) -> list[float]:
    return [box[i + 3] - box[i] for i in range(3)]


def _union(boxes) -> list[float]:
    b = np.asarray(list(boxes), dtype=float)
    return [*b[:, :3].min(axis=0).tolist(), *b[:, 3:].max(axis=0).tolist()]


def world_box(local_box, matrix: np.ndarray) -> list[float]:
    """World bounding box (mm) of an asset-frame box under a 3x4 matrix."""
    corners = np.array([[local_box[i], local_box[j], local_box[k]] for i in (0, 3) for j in (1, 4) for k in (2, 5)])
    world = corners @ matrix[:, :3].T + matrix[:, 3]
    return [*world.min(axis=0).tolist(), *world.max(axis=0).tolist()]


def matrix_of(pose: dict) -> np.ndarray:
    """3x4 asset-frame -> world matrix (mm) of a ledger pose."""
    angle, s = math.radians(pose["rotation_degrees"]), pose["scale"]
    c, n = math.cos(angle) * s, math.sin(angle) * s
    return np.array([[c, -n, 0, pose["x_mm"]], [n, c, 0, pose["y_mm"]], [0, 0, s, pose["z_mm"]]], dtype=float)


def pose_of(matrix: np.ndarray) -> tuple[dict, dict] | None:
    """(pose, shape) of a 3x4 matrix. ``shape`` holds what x, y, z, rotation and one scale cannot say: ``mirrored``
    (left and right swapped, the front kept), ``tilted`` (not standing upright), ``scale_xyz``."""
    matrix = np.asarray(matrix, dtype=float)
    linear = matrix[:, :3]
    lengths = np.linalg.norm(linear, axis=0)
    determinant = float(np.linalg.det(linear))
    if not np.isfinite(matrix).all() or lengths.min() <= 0 or abs(determinant) < 1e-12 * lengths.prod():
        return None
    _, b, c = linear.T
    shape: dict[str, Any] = {}
    if determinant < 0:
        shape["mirrored"] = True
    if c[2] <= 0 or math.hypot(c[0], c[1]) > 1e-3 * lengths[2]:
        shape["tilted"] = True
    if lengths.max() - lengths.min() > 1e-3 * lengths.max():
        shape["scale_xyz"] = [round(float(v), 5) for v in lengths]
    return _tidy({"x_mm": matrix[0][3], "y_mm": matrix[1][3], "z_mm": matrix[2][3],
                  "rotation_degrees": math.degrees(math.atan2(-b[0], b[1])) % 360.0,
                  "scale": abs(determinant) ** (1 / 3)}), shape


def _tidy(pose: dict) -> dict:
    out = {k: round(float(pose[k]), 6 if k == "scale" else 4) + 0.0
           for k in ("x_mm", "y_mm", "z_mm", "rotation_degrees", "scale")}
    if out["rotation_degrees"] >= 360.0:
        out["rotation_degrees"] -= 360.0
    return out


def same_pose(a: dict, b: dict) -> bool:
    turn = abs(a["rotation_degrees"] - b["rotation_degrees"]) % 360.0
    return (max(abs(a[k] - b[k]) for k in ("x_mm", "y_mm", "z_mm")) <= POSITION_MM
            and min(turn, 360.0 - turn) <= ROTATION_DEG and abs(a["scale"] - b["scale"]) <= SCALE * max(1.0, b["scale"]))


def _reference_matrix(obj: dict) -> np.ndarray | None:
    """A loose mesh's transform, from four of its vertices: where they were in the asset's frame (pose_ref)
    and where they are now. None when the mesh was edited or never carried a reference."""
    parts = obj["tags"].get(POSE_REF, "").split("|")
    if not obj["ref_points_mm"] or len(parts) < 4:
        return None
    try:
        local = np.array([float(v) for v in parts[3].split(",")]).reshape(4, 3)
        world = np.array(obj["ref_points_mm"], dtype=float).reshape(4, 3)
        return np.linalg.solve(np.hstack([local, np.ones((4, 1))]), world).T
    except (ValueError, np.linalg.LinAlgError):
        return None


def _item(objects: list[dict], matrix: np.ndarray | None) -> dict:
    tags = objects[0]["tags"]
    return {
        "guids": [o["id"] for o in objects], "objects": objects, "tags": tags, "asset_id": tags.get("asset_id", ""),
        "matrix": matrix, "bounds_mm": _union(o["bounds_mm"] for o in objects),
        "hidden": not any(o["visible"] for o in objects),
        # Rhino copies user text but gives the copy a new id, so the original is the one whose tag still matches.
        "original": any(o["tags"].get("instance_guid") == o["id"] for o in objects),
    }


def placed_items(document: dict, get_asset: GetAsset) -> tuple[list[dict], int]:
    """(items, number of exploded block parts left out): one item per placed thing. A block is one object; an
    asset placed as loose meshes can be several, which belong together when they share one transform (a copy
    has another)."""
    items, loose, exploded = [], {}, 0
    for obj in document["objects"]:
        tags = obj["tags"]
        if "drawing_of" in tags:
            continue                                        # linework draw_clean_block made from a block
        if obj["transform"] is not None:
            items.append(_item([obj], np.array(obj["transform"], dtype=float).reshape(3, 4)))
        elif "part_role" in tags and "instance_id" not in tags:
            exploded += 1
        elif tags.get("asset_id") or tags.get("instance_id"):
            loose.setdefault((tags.get("scene_id"), tags.get("instance_id"), tags.get("asset_id")), []).append(obj)
        else:
            items.append(_item([obj], None))                # known only through the ledger's link
    for (_, _, asset_id), objects in loose.items():
        posed: list[tuple[np.ndarray, list[dict]]] = []
        rest = []
        for obj in sorted(objects, key=lambda o: o["id"]):
            matrix = _reference_matrix(obj)
            if matrix is None:
                rest.append(obj)
                continue
            for other, group in posed:
                # Two copies in one spot share the transform too, but then a part's reference repeats.
                if (np.abs(matrix - other) <= [1e-3, 1e-3, 1e-3, POSITION_MM]).all() and \
                        all(o["tags"][POSE_REF] != obj["tags"][POSE_REF] for o in group):
                    group.append(obj)
                    break
            else:
                posed.append((matrix, [obj]))
        items += [_item(group, matrix) for matrix, group in posed]
        items += [_item(group, None) for group in _whole_assets(rest, get_asset(asset_id) if asset_id else None)]
    return items, exploded


def _whole_assets(objects: list[dict], asset: dict | None) -> list[list[dict]]:
    """Loose objects without a transform, grouped into whole assets: an object as tall and wide as the asset is
    one; smaller ones are parts, joined while the group still fits the asset's size."""
    if not asset or len(objects) < 2:
        return [[o] for o in objects]
    w, d, h = _size(_local_box(asset))
    whole: list[list[dict]] = []
    parts: list[list[dict]] = []
    for obj in objects:
        x, y, z = _size(obj["bounds_mm"])
        if z >= 0.95 * h and min(x, y) >= 0.9 * min(w, d):
            whole.append([obj])
            continue
        for group in parts:
            x, y, z = _size(_union(o["bounds_mm"] for o in [*group, obj]))
            if max(x, y) <= 1.03 * math.hypot(w, d) and z <= 1.03 * h + 5:
                group.append(obj)
                break
        else:
            parts.append([obj])
    return whole + parts


def _locate(item: dict, asset: dict, row: dict | None = None) -> dict:
    """Pose, world box and shape of one item. Blocks and referenced meshes have a real transform. For other
    objects the box shows how far they moved since the ledger last saw them (``row``); a turn is estimated."""
    local, actual = _local_box(asset), item["bounds_mm"]
    middle = [(actual[i] + actual[i + 3]) / 2 for i in range(3)]
    size = _size(actual)
    read = pose_of(item["matrix"]) if item["matrix"] is not None else None
    if read:
        pose, shape = read
        expected = world_box(local, item["matrix"])
        slack = max(50.0, 0.08 * max(_size(expected)))
        off = max(abs((expected[i] + expected[i + 3]) / 2 - middle[i]) for i in range(3))
        outside = max(max(expected[i] - actual[i], actual[i + 3] - expected[i + 3]) for i in range(3))
        if max(off, outside) <= slack and size[2] >= 0.5 * _size(expected)[2]:
            return {"pose": pose, "bounds_mm": expected, "shape": shape}
        # Not the library's geometry at its own insertion point (an edited or foreign block): trust Rhino's box.
        if off > slack:
            pose = _tidy({**pose, "x_mm": middle[0], "y_mm": middle[1], "z_mm": actual[2]})
        return {"pose": pose, "bounds_mm": actual, "shape": {**shape, "differs_from_library": True}}
    if row:
        seen = (row["metadata"].get("document") or {}).get("bounds_mm")
        before = seen or row["bounds_mm"]
        slack = BOUNDS_MM if seen else max(50.0, 0.08 * max(size))
        if all(abs(a - b) <= slack for a, b in zip(_size(before), size)):
            shift = [middle[0] - (before[0] + before[3]) / 2, middle[1] - (before[1] + before[4]) / 2, actual[2] - before[2]]
            if not seen and max(map(abs, shift)) <= slack:
                shift = [0.0, 0.0, 0.0]                     # the catalogue and modelled sizes differ a little
            moved = {k: row["pose"][k] + v for k, v in zip(("x_mm", "y_mm", "z_mm"), shift)}
            return {"pose": _tidy({**row["pose"], **moved}), "bounds_mm": actual, "shape": {}}
    w, d, h = _size(local)
    scale = size[2] / h if h > 0 and size[2] > 0 else 1.0
    scale = 1.0 if abs(scale - 1) <= 0.03 else scale
    straight = abs(size[0] - w * scale) + abs(size[1] - d * scale) <= abs(size[0] - d * scale) + abs(size[1] - w * scale)
    pose = _tidy({"x_mm": middle[0], "y_mm": middle[1], "z_mm": actual[2],
                  "rotation_degrees": 0.0 if straight else 90.0, "scale": scale})
    return {"pose": pose, "bounds_mm": actual, "shape": {"rotation_assumed": True}}


# -- rooms -----------------------------------------------------------------------------------------

def tagged_rooms(document: dict) -> list[dict]:
    """Rooms marked with define_room (``almond:room``) as boxes: the objects of one name together, a boundary
    curve raised by its room height."""
    groups: dict[str, dict] = {}
    for obj in document["room_objects"]:
        box = [float(v) for v in obj["bounds_mm"]]
        try:
            height = float(obj.get("height_m") or 0) * 1000 if obj.get("is_curve") else 0.0
        except ValueError:
            height = 0.0
        box[5] = max(box[5], box[2] + height)
        groups.setdefault(obj["name"].casefold(), {"name": obj["name"], "boxes": []})["boxes"].append(box)
    return [{"name": g["name"], "bounds_mm": _union(g["boxes"])} for g in groups.values()]


def room_at(rooms: dict[str, dict], bounds_mm) -> str | None:
    """The smallest room whose box holds the middle of these bounds in plan and their underside in height."""
    x, y, z = (bounds_mm[0] + bounds_mm[3]) / 2, (bounds_mm[1] + bounds_mm[4]) / 2, bounds_mm[2]
    inside = [(math.prod(_size(r["bounds_mm"])), room_id) for room_id, r in rooms.items()
              if r["bounds_mm"][0] <= x <= r["bounds_mm"][3] and r["bounds_mm"][1] <= y <= r["bounds_mm"][4]
              and r["bounds_mm"][2] - 50 <= z < r["bounds_mm"][5]]
    return min(inside)[1] if inside else None


def room_after_move(rooms: dict[str, dict], room_id: str | None, bounds_mm) -> str | None:
    """The room of an item that now has these bounds: its own while it stands in it, else the one it stands in."""
    if room_id and room_at({room_id: rooms[room_id]}, bounds_mm):
        return room_id
    return room_at(rooms, bounds_mm) or room_id


# -- comparing -------------------------------------------------------------------------------------

def _derived(prefix: str, *parts: str) -> str:
    """An id every computer derives alike, so a preview, a later sync and another machine agree on it."""
    return f"{prefix}_{hashlib.sha256('|'.join(parts).encode('utf-8')).hexdigest()[:12]}"


def scenes_in(document: dict) -> set[str]:
    """Ids of the scenes this document holds: its records, or for a bridge that cannot show them the tags on its
    objects (which pasted objects bring along from the document they come from)."""
    if document["reads_scene_record"]:
        return set(document["scenes"])
    return {o["tags"]["scene_id"] for o in document["objects"] if o["tags"].get("scene_id", NONE) != NONE}


def holds(state: dict, document: dict) -> bool | None:
    """Whether this is the scene's document: True, False, or None when nothing says so either way (the scene was
    never saved to a document, or an older bridge cannot show its record).

    An object pasted into another document keeps its tags, and its Rhino id too when that is free there. So once a
    scene has a document, only the scene record (or the same file) shows that it lives here, not its objects.
    """
    scene_id, known = state["scene_id"], state["document_key"]
    if scene_id in document["scenes"] or known is not None and document["document_key"] == known:
        return True
    linked = {g for row in state["instances"].values() for g in row["guids"]}
    if not document["reads_scene_record"] or state["exists"] and known is None:
        here = any(o["tags"].get("scene_id") == scene_id or o["id"] in linked for o in document["objects"])
    else:       # linked but never tagged: Rhino did not take the tags, and the file was saved under a new name since
        here = not document["scenes"] and any(o["id"] in linked and "scene_id" not in o["tags"] for o in document["objects"])
    if here:
        return True
    return None if known is None or not document["reads_scene_record"] else False


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _decode(text: str) -> dict:
    try:
        value = json.loads(text)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def scene_entry(name: str, units: str) -> dict[str, str]:
    return {"scene": _json({"schema": SCHEMA, "name": name, "units": units})}


def room_entry(room: dict) -> dict[str, str]:
    return {f"room:{room['room_id']}": _json({"name": room["name"], "bounds_mm": room["bounds_mm"]})}


def planned_entry(row: dict) -> dict[str, str]:
    return {f"planned:{row['instance_id']}": _json({"asset_id": row["asset_id"], "room_id": row["room_id"],
                                                    "locked": row["locked"], **row["pose"]})}


def instance_tags(scene_id: str, row: dict) -> dict[str, str]:
    """The user text a placed object carries for its ledger row, besides its own ``instance_guid``."""
    return {"scene_id": scene_id, "instance_id": row["instance_id"], "asset_id": row["asset_id"],
            "room_id": row["room_id"] or NONE, "locked": "true" if row["locked"] else "false"}


UNTRACK = {"scene_id": NONE, "instance_id": "", "room_id": "", "locked": "", "instance_guid": ""}


def _brief(pose: dict) -> dict:
    return {k: round(v, 3 if k == "scale" else 1) for k, v in pose.items()}


def _shape(row: dict) -> dict:
    kept = (row["metadata"].get("document") or {}).items()
    return {k: v for k, v in kept if k not in ("guids", "bounds_mm", "rotation_assumed")}


class _Plan:
    """What plan_sync collects on the way."""

    def __init__(self, state: dict, document: dict, get_asset: GetAsset, decided: dict[str, dict]):
        self.state, self.document, self.get_asset, self.decided = state, document, get_asset, decided
        self.scene_id, self.pending = state["scene_id"], state["pending"]
        self.record = document["scenes"].get(self.scene_id, {})
        self.alone = scenes_in(document) <= {self.scene_id}
        self.differences: list[dict] = []
        self.before: dict[str, dict] = {}
        self.notes: list[str] = []
        self.rooms = dict(state["rooms"])
        self.remove_rooms: list[str] = []
        self.instances: dict[str, dict] = {}
        self.placed: dict[str, dict] = {}
        self.stamps: list[dict] = []
        self.unknown_assets: dict[str, list[str]] = {}

    def differ(self, change: str, **what) -> None:
        if "from_" in what:
            what["from"] = what.pop("from_")
        self.differences.append({"change": change, **{k: v for k, v in what.items() if v not in (None, {})}})

    # rooms ..........................................................................................

    def _put_room(self, change: str, room: dict, source: str | None = None) -> None:
        if room["room_id"] in self.state["rooms"]:
            self.before[room["room_id"]] = self.state["rooms"][room["room_id"]]
        self.rooms[room["room_id"]] = room
        self.differ(change, room_id=room["room_id"], name=room["name"],
                    bounds_mm=[round(v, 1) for v in room["bounds_mm"]], source=source)

    def compare_rooms(self) -> None:
        """Rooms from the document's record, then from the Rhino objects tagged as rooms."""
        pending, rooms = self.pending["rooms"], self.rooms
        recorded = {k[5:]: _decode(v) for k, v in self.record.items() if k.startswith("room:")}
        for room_id, data in recorded.items():
            bounds = data.get("bounds_mm")
            newer_here = room_id in pending or self.state["legacy"] and room_id in rooms
            if newer_here or room_id in self.state["other_room_ids"] or not isinstance(bounds, list) or len(bounds) != 6:
                continue
            room = {"room_id": room_id, "name": str(data.get("name") or room_id), "bounds_mm": [float(v) for v in bounds],
                    "metadata": rooms[room_id]["metadata"] if room_id in rooms else {}}
            if room != rooms.get(room_id):
                self._put_room("room_changed" if room_id in rooms else "room_added", room)
        if self.record and not self.state["legacy"]:
            self.remove_rooms = [i for i, room in rooms.items() if i not in recorded and i not in pending
                                 and room["metadata"].get("source") != ROOM_OBJECTS]
        by_name = {room["name"].casefold(): i for i, room in rooms.items() if i not in self.remove_rooms}
        seen, source = set(), "room objects in Rhino"
        for found in tagged_rooms(self.document):
            name, box = found["name"], found["bounds_mm"]
            if min(_size(box)) <= 0:
                self.notes.append(f"Room '{name}' is flat in Rhino (a boundary curve needs a room height), so it was left out.")
                continue
            seen.add(name.casefold())
            room_id = by_name.get(name.casefold())
            if room_id is None and self.alone:
                self._put_room("room_added", {"room_id": _derived("room", self.scene_id, name.casefold()), "name": name,
                                              "bounds_mm": box, "metadata": {"source": ROOM_OBJECTS}}, source)
            elif room_id and max(abs(a - b) for a, b in zip(rooms[room_id]["bounds_mm"], box)) > BOUNDS_MM:
                self._put_room("room_changed", {**rooms[room_id], "bounds_mm": box}, source)
        # An unreadable object may be the room's: then nothing says the room is gone.
        if self.document["reads_scene_record"] and not self.document["unreadable"]:
            self.remove_rooms += [i for i, room in rooms.items() if room["metadata"].get("source") == ROOM_OBJECTS
                                  and room["name"].casefold() not in seen]
        for room_id in self.remove_rooms:
            self.before[room_id] = self.state["rooms"][room_id]
            self.differ("room_removed", room_id=room_id, name=rooms.pop(room_id)["name"])

    # placed items ...................................................................................

    def _new_id(self, item: dict) -> str:
        """The ledger id of an object found in Rhino. A pasted one can share its Rhino id with a row of the scene
        it came from, so there the scene is part of it."""
        return _derived("instance", *([self.scene_id] if "pasted_from" in item else []), item["guids"][0])

    def match_items(self) -> dict[str, dict]:
        """{instance_id: item} for every placed item of this scene."""
        rows, pending = self.state["instances"], self.pending["instances"]
        items, self.exploded = placed_items(self.document, self.get_asset)
        by_guid = {g: i for i, row in rows.items() for g in row["guids"]}
        dropped = {g for i, guids in pending.items() if i not in rows for g in guids}
        claims: dict[str, list[dict]] = {}
        copies: list[tuple[str, dict]] = []
        untagged, others = [], 0
        for item in items:
            tags = item["tags"]
            link = next((by_guid[g] for g in item["guids"] if g in by_guid), None)
            scene, instance_id = tags.get("scene_id"), tags.get("instance_id")
            if link is None and (dropped & set(item["guids"]) or instance_id in pending and instance_id not in rows
                                 and not pending[instance_id]):
                # taken out of the ledger while the document was out of reach
                self.stamps += [{"guid": g, "tags": UNTRACK} for g in item["guids"]]
                continue
            if scene == NONE and link is None:
                continue
            if scene not in (None, NONE, self.scene_id):
                if not self.document["reads_scene_record"] or not self.alone:
                    others += 1
                    continue
                instance_id, item["pasted_from"] = None, scene      # its scene stayed in the document it came from
            if self.get_asset(item["asset_id"]) is None:
                if link is None:
                    if item["asset_id"]:
                        self.unknown_assets.setdefault(item["asset_id"], []).extend(item["guids"])
                    continue
                item["asset_id"] = rows[link]["asset_id"]
            if instance_id in self.state["other_instance_ids"]:
                instance_id, item["pasted_from"] = None, "another scene"
            # A new id that was saved here but did not reach the document still shows the old tag.
            if link and (instance_id is None or link in pending or link == self._new_id(item)):
                instance_id = link
            if instance_id in pending and instance_id not in rows:
                copies.append((instance_id, item))          # a copy of an item that was taken out
            elif instance_id:
                claims.setdefault(instance_id, []).append(item)
            elif "pasted_from" not in item and set(item["guids"]) & self.state["other_guids"]:
                others += 1
            else:
                untagged.append(item)
        if others:
            self.notes.append(f"{others} placed object(s) belong to another scene.")

        found: dict[str, dict] = {}
        for instance_id, group in claims.items():
            row = rows.get(instance_id)

            def rank(item: dict) -> tuple:
                read = pose_of(item["matrix"]) if row and item["matrix"] is not None else None
                return (not item["original"], not (row and set(item["guids"]) & set(row["guids"])),
                        not (read and same_pose(read[0], row["pose"])), item["guids"][0])

            first, *rest = sorted(group, key=rank)
            found[instance_id] = first
            copies += [(instance_id, item) for item in rest]
        for source, item in copies:
            item["copy_of"] = source
            found[self._new_id(item)] = item
        self._match_untagged(untagged, found)
        return found

    def _match_untagged(self, untagged: list[dict], found: dict[str, dict]) -> None:
        """Objects without an instance tag: an item the ledger already expects there, else a library object
        nobody registered yet."""
        rows = self.state["instances"]
        free = [i for i, row in rows.items() if i not in found and not row["guids"]]
        pairs = []
        for n, item in enumerate(untagged):
            same_asset = [i for i in free if rows[i]["asset_id"] == item["asset_id"]]
            pose = _locate(item, self.get_asset(item["asset_id"]))["pose"] if same_asset else None
            for i in same_asset:
                distance = math.dist(*([p[k] for k in ("x_mm", "y_mm", "z_mm")] for p in (pose, rows[i]["pose"])))
                # Before 0.9 nothing linked a row to its object, so there the nearest one is meant.
                if distance <= LINK_MM or self.state["legacy"]:
                    pairs.append((distance, n, i))
        taken, assumed = set(), []
        for distance, n, instance_id in sorted(pairs):
            if n not in taken and instance_id not in found:
                taken.add(n)
                untagged[n]["linked"] = True
                found[instance_id] = untagged[n]
                if distance > LINK_MM:
                    assumed.append(instance_id)
        if assumed:
            self.notes.append("Registered before 0.9 without a link to Rhino, so matched to the nearest object of the same asset: "
                              + ", ".join(sorted(assumed)) + ".")
        unassigned = 0
        for n, item in enumerate(untagged):
            if n in taken:
                continue
            furniture = self.get_asset(item["asset_id"]).get("library_id") == "generated_assets"
            if "pasted_from" in item or self.alone and furniture:
                found[self._new_id(item)] = item
            else:
                unassigned += 1
        if unassigned:
            self.notes.append(f"{unassigned} placed object(s) belong to no scene (drawing assets, or this document holds several "
                              "scenes). Register the ones to check with register_scene_instance.")

    def compare_item(self, instance_id: str, item: dict) -> None:
        row, tags, rooms = self.state["instances"].get(instance_id), item["tags"], self.rooms
        copy_of = item.get("copy_of")
        place = _locate(item, self.get_asset(item["asset_id"]), row or self.state["instances"].get(copy_of))
        shape, old_shape = place["shape"], _shape(row) if row else {}
        same = row is not None and same_pose(place["pose"], row["pose"])
        moved = row is not None and not same
        untouched = same and not shape and not old_shape and item["matrix"] is not None

        # Room and lock: the object's tags, unless the ledger has a newer edit or the object never had them.
        if row and (instance_id in self.pending["instances"] or "room_id" not in tags or item.get("linked")):
            room_id, locked = row["room_id"], row["locked"]
        else:
            room_id, locked = tags.get("room_id"), tags.get("locked") == "true"
        room_id = room_id if room_id in rooms else None
        if copy_of or moved or row is None and "room_id" not in tags:
            room_id = room_after_move(rooms, room_id, place["bounds_mm"])
        decided = self.decided.get(instance_id, {})
        room_id, locked = decided.get("room_id", room_id), decided.get("locked", locked)
        self.placed[instance_id] = {"pose": place["pose"], "shape": shape, "has_transform": item["matrix"] is not None}

        new = {
            "instance_id": instance_id, "asset_id": item["asset_id"], "room_id": room_id, "locked": locked,
            "rhino_guid": row["rhino_guid"] if row and row["rhino_guid"] in item["guids"] else item["guids"][0],
            "guids": item["guids"], "pose": row["pose"] if same else place["pose"],
            "bounds_mm": row["bounds_mm"] if untouched else place["bounds_mm"],
            "metadata": {**(row["metadata"] if row else {}), "document": {
                "guids": item["guids"], "bounds_mm": [round(v, 3) for v in item["bounds_mm"]], **shape}},
        }
        about = {"instance_id": instance_id, "asset_id": item["asset_id"], "rhino_guid": new["rhino_guid"],
                 "room_id": room_id, "shape": {k: v for k, v in shape.items() if k != "rotation_assumed"}}
        room_before = row["room_id"] if row and row["room_id"] != room_id else None
        if row is None:
            self.differ("copied" if copy_of else "added", **about, to=_brief(new["pose"]), copy_of=copy_of,
                        pasted_from=item.get("pasted_from"))
        elif item.get("linked") or moved:
            self.differ("linked" if item.get("linked") else "moved", **about, to=_brief(new["pose"]),
                        from_=_brief(row["pose"]) if moved else None, room_before=room_before,
                        locked=True if moved and locked else None)
        elif about["shape"] != old_shape:
            self.differ("reshaped", **about)
        elif (row["room_id"], row["locked"], row["asset_id"]) != (room_id, locked, new["asset_id"]):
            self.differ("changed", **about, locked=locked, room_before=room_before)
        if row and 0 < len(item["guids"]) < len(row["guids"]):
            self.notes.append(f"{instance_id}: {len(item['guids'])} of its {len(row['guids'])} parts are left in Rhino.")
        if row and row != new:
            self.before[instance_id] = row
        self.instances[instance_id] = new
        self._stamp(new, item)

    def _stamp(self, row: dict, item: dict) -> None:
        """The tags each object still lacks, and a pose reference for a loose mesh without a usable one."""
        for obj in item["objects"]:
            want = {**instance_tags(self.scene_id, row), "instance_guid": obj["id"]}
            tags = {k: v for k, v in want.items() if obj["tags"].get(k) != v}
            stamp = {"guid": obj["id"], "instance_id": row["instance_id"], "tags": tags}
            reference = obj["tags"].get(POSE_REF, "")
            # An older bridge cannot read a reference back, so there one that exists is left alone.
            readable = self.document["reads_scene_record"] and reference != "flat"
            if obj["kind"] == "Mesh" and item["matrix"] is None and (readable or not reference):
                stamp["reference_pose"] = row["pose"]
            if tags or "reference_pose" in stamp:
                self.stamps.append(stamp)

    def compare_rest(self, found: dict[str, dict]) -> None:
        """Rows without an object in the document: deleted, or planned and never drawn."""
        rows = self.state["instances"]
        self.planned: list[str] = []
        self.remove_instances: list[str] = []
        in_blocks, unreadable = [], []
        for instance_id, row in rows.items():
            if instance_id in found:
                continue
            removed = self.decided.get(instance_id, {}).get("removed")
            if not row["guids"] and not removed:
                self.planned.append(instance_id)
            elif not removed and instance_id in self.document["nested_instance_ids"]:
                in_blocks.append(instance_id)
            elif not removed and set(row["guids"]) & set(self.document["unreadable"]):
                unreadable.append(instance_id)              # still in the document, so not deleted
            else:
                self.remove_instances.append(instance_id)
                self.before[instance_id] = row
                self.differ("removed", instance_id=instance_id, asset_id=row["asset_id"], from_=_brief(row["pose"]))
        if in_blocks:
            self.notes.append("Grouped into blocks made in Rhino, so kept at their last known place: " + ", ".join(sorted(in_blocks)) + ".")
        if unreadable:
            self.notes.append("Rhino has no valid geometry for these, so kept at their last known place: "
                              + ", ".join(sorted(unreadable)) + ".")
        for entry, text in self.record.items():
            instance_id = entry[8:]
            if (entry.startswith("planned:") and instance_id not in found and instance_id not in self.pending["instances"]
                    and instance_id not in self.state["other_instance_ids"] and not rows.get(instance_id, {}).get("guids")):
                self._compare_planned(instance_id, _decode(text))

    def _compare_planned(self, instance_id: str, data: dict) -> None:
        row, asset_id = self.state["instances"].get(instance_id), str(data.get("asset_id"))
        asset = self.get_asset(asset_id)
        try:
            pose = {k: float(data[k]) for k in ("x_mm", "y_mm", "z_mm", "rotation_degrees", "scale")}
        except (KeyError, TypeError, ValueError):
            return
        if asset is None:
            self.unknown_assets.setdefault(asset_id, [])
            return
        new = {"instance_id": instance_id, "asset_id": asset_id, "locked": bool(data.get("locked")),
               "room_id": data.get("room_id") if data.get("room_id") in self.rooms else None,
               "rhino_guid": None, "guids": [], "pose": pose, "metadata": row["metadata"] if row else {},
               "bounds_mm": world_box(_local_box(asset), matrix_of(pose))}
        about = {"instance_id": instance_id, "asset_id": asset_id, "room_id": new["room_id"], "to": _brief(pose)}
        if row and self.state["legacy"]:
            return                                          # edits before the first sync were not noted: the ledger is newer
        if row is None:
            self.planned.append(instance_id)
            self.differ("planned_added", **about)
        elif (row["pose"], row["room_id"], row["locked"]) != (pose, new["room_id"], new["locked"]):
            self.before[instance_id] = row
            self.differ("planned_changed", **about, from_=_brief(row["pose"]))
        else:
            return
        self.instances[instance_id] = new

    # the result .....................................................................................

    def _entries(self, name: str, units: str, found: dict[str, dict]) -> dict[str, str]:
        """Scene record entries the document lacks ('' removes one)."""
        rows, pending = self.state["instances"], self.pending
        wanted = scene_entry(name, units)
        for room in self.rooms.values():
            if room["metadata"].get("source") != ROOM_OBJECTS:
                wanted.update(room_entry(room))
        for instance_id in self.planned:
            row = self.instances.get(instance_id) or rows[instance_id]
            wanted.update(planned_entry({**row, "room_id": row["room_id"] if row["room_id"] in self.rooms else None}))
        if self.document["reads_scene_record"]:
            stale = {k for k in self.record if k not in wanted and k.startswith(("room:", "planned:"))}
            return {**{k: v for k, v in wanted.items() if _decode(self.record.get(k, "")) != _decode(v)},
                    **dict.fromkeys(stale, "")}
        # An older bridge does not show the record: write what this ledger changed since it last did.
        edited = {f"room:{i}" for i in pending["rooms"]} | {f"planned:{i}" for i in pending["instances"]}
        if self.state["synced_at"]:
            wanted = {k: v for k, v in wanted.items() if k in edited}
        drawn = {f"planned:{i}" for i in found if i in rows and not rows[i]["guids"]}
        return {**wanted, **dict.fromkeys((edited | drawn) - set(wanted), "")}

    def result(self) -> dict:
        state, document = self.state, self.document
        self.compare_rooms()
        found = self.match_items()
        for instance_id, item in found.items():
            self.compare_item(instance_id, item)
        self.compare_rest(found)
        create, name, units = None, state["name"], state["units"]
        if not state["exists"]:
            header = _decode(self.record.get("scene", ""))
            name = str(header.get("name") or f"Scene from {PureWindowsPath(document['name']).stem}")
            units = str(header.get("units") or "mm")
            create = {"name": name, "units": units}
        entries = self._entries(name, units, found)

        if self.unknown_assets:
            self.notes.append("Not tracked, because the asset is not in this computer's libraries: "
                              + ", ".join(sorted(self.unknown_assets)) + ".")
        if self.exploded:
            self.notes.append(f"{self.exploded} part(s) of exploded blocks are not tracked as furniture.")
        if document["unreadable"]:
            self.notes.append(f"{len(document['unreadable'])} object(s) without valid geometry were skipped.")
        if not document["reads_scene_record"]:
            self.notes.append("This almondbridge version cannot show the rooms and planned items kept in the document, so the "
                              "ledger's own were used. Update almondbridge to read them.")
        assumed = sorted(i for i, r in self.instances.items() if (r["metadata"].get("document") or {}).get("rotation_assumed"))
        if assumed:
            self.notes.append("Rotation estimated from the outline (meshes without a placement reference): " + ", ".join(assumed) + ".")
        # Edits to write; none once the document has them all.
        unsaved = {kind: dict(self.pending[kind]) if entries or self.stamps else {} for kind in ("rooms", "instances")}
        for key in entries:
            kind, _, item_id = key.partition(":")
            if item_id:
                unsaved["rooms" if kind == "room" else "instances"].setdefault(item_id, [])
        for stamp in self.stamps:
            if "instance_id" in stamp:
                unsaved["instances"].setdefault(stamp["instance_id"], [])
        rows = state["instances"]
        return {
            "scene_id": self.scene_id, "create_scene": create, "ledger_revision": state["revision"],
            "document": {"key": document["document_key"], "name": document["name"], "units": document["units"]},
            "differences": self.differences, "before": self.before, "notes": self.notes,
            "rooms": [room for i, room in self.rooms.items() if room != state["rooms"].get(i)],
            "remove_rooms": self.remove_rooms,
            "instances": [row for i, row in self.instances.items() if row != rows.get(i)],
            "remove_instances": self.remove_instances,
            "entries": entries, "stamps": self.stamps, "pending": unsaved,
            # the whole scene once the plan is applied, and where each item with a Rhino object was read
            "layout": {"rooms": self.rooms, "instances": {
                **{i: row for i, row in rows.items() if i not in self.remove_instances}, **self.instances}},
            "placed": self.placed,
            "planned": sorted(self.planned), "hidden": sorted(i for i, item in found.items() if item["hidden"]),
            "not_tracked": sorted(g for guids in self.unknown_assets.values() for g in guids),
        }


def plan_sync(state: dict, document: dict, get_asset: GetAsset, decided: dict[str, dict] | None = None) -> dict:
    """Compare a ledger scene (AlmondStore.scene_state) with a document (read_document).

    Changes nothing. ``differences`` is what to show a person; ``rooms``, ``instances`` and ``remove_*`` are the
    rows AlmondStore writes; ``entries`` and ``stamps`` are what the document still lacks (stamp_script). A ledger
    edit made while the document was out of reach (``pending``) wins over the document; everywhere else the
    document wins.

    ``decided`` ({instance_id: {"room_id", "locked", "removed"}}, any of them) is what a scene edit says outright
    (scene_edit.py): that room rather than the one the item was moved into, and a planned item that goes.
    """
    return _Plan(state, document, get_asset, decided or {}).result()


# -- writing the document --------------------------------------------------------------------------

# Shared by stamp_script and the placement scripts, so a placement writes its tags in its own undo step.
# RhinoCommon 8.0 API only. No method may be called Run: the bridge takes the first type that has one.
HELPER_CS = r'''
public static class AlmondScene
{
    // The identity SceneMetadata.DocumentKey reports.
    public static string Key(Rhino.RhinoDoc doc)
    {
        return !string.IsNullOrWhiteSpace(doc.Path)
            ? "file:" + System.IO.Path.GetFullPath(doc.Path).ToLowerInvariant()
            : "session:" + System.Diagnostics.Process.GetCurrentProcess().Id + ":" + doc.RuntimeSerialNumber;
    }

    // By the scene record only: objects pasted from the scene's document bring its tags along.
    public static bool Holds(Rhino.RhinoDoc doc, string sceneId)
    {
        for (int i = 0; i < doc.Strings.Count; i++)
        {
            string key = doc.Strings.GetKey(i);
            if (key != null && key.StartsWith("almond:scene:" + sceneId + "\\", System.StringComparison.Ordinal)) return true;
        }
        return false;
    }

    // entry, text pairs of the scene record; empty text removes the entry
    public static void Record(Rhino.RhinoDoc doc, string sceneId, string[] pairs)
    {
        for (int i = 0; i + 1 < pairs.Length; i += 2)
        {
            if (pairs[i + 1].Length == 0) doc.Strings.Delete("almond:scene:" + sceneId, pairs[i]);
            else doc.Strings.SetString("almond:scene:" + sceneId, pairs[i], pairs[i + 1]);
        }
    }

    // tag, value pairs for one object; an empty value removes the tag, "@self" is the object's own id
    public static bool Tag(Rhino.RhinoDoc doc, System.Guid id, string[] pairs)
    {
        var o = doc.Objects.FindId(id);
        if (o == null) return false;
        var a = o.Attributes.Duplicate();
        for (int i = 0; i + 1 < pairs.Length; i += 2)
        {
            if (pairs[i + 1].Length == 0) a.DeleteUserString("almond:" + pairs[i]);
            else a.SetUserString("almond:" + pairs[i], pairs[i + 1] == "@self" ? id.ToString() : pairs[i + 1]);
        }
        return doc.Objects.ModifyAttributes(o, a, true);
    }

    // Four vertices that span the mesh, in the asset's own frame (mm). Moving, turning, scaling or mirroring a
    // mesh keeps its vertex order, so where they are later gives the transform a loose mesh does not have.
    // "flat" when the mesh spans no volume: its transform cannot be read back this way.
    public static string Reference(Rhino.RhinoDoc doc, System.Guid id, double x, double y, double z, double degrees, double scale)
    {
        var o = doc.Objects.FindId(id);
        var mesh = o == null ? null : o.Geometry as Rhino.Geometry.Mesh;
        if (mesh == null || mesh.Vertices.Count < 4) return "flat";
        double mm = Rhino.RhinoMath.UnitScale(doc.ModelUnitSystem, Rhino.UnitSystem.Millimeters);
        var placed = Rhino.Geometry.Transform.Translation(x, y, z)
            * Rhino.Geometry.Transform.Rotation(Rhino.RhinoMath.ToRadians(degrees), Rhino.Geometry.Vector3d.ZAxis, Rhino.Geometry.Point3d.Origin)
            * Rhino.Geometry.Transform.Scale(Rhino.Geometry.Point3d.Origin, scale);
        Rhino.Geometry.Transform back;
        if (!placed.TryGetInverse(out back)) return "flat";
        int n = mesh.Vertices.Count;
        var p = new Rhino.Geometry.Point3d[n];
        for (int i = 0; i < n; i++) { p[i] = mesh.Vertices.Point3dAt(i) * mm; p[i].Transform(back); }
        var middle = mesh.GetBoundingBox(true).Center * mm;
        middle.Transform(back);
        int a = Farthest(p, q => q.DistanceTo(middle));
        int b = Farthest(p, q => q.DistanceTo(p[a]));
        var axis = p[b] - p[a];
        int c = Farthest(p, q => Rhino.Geometry.Vector3d.CrossProduct(axis, q - p[a]).Length);
        var normal = Rhino.Geometry.Vector3d.CrossProduct(axis, p[c] - p[a]);
        int d = Farthest(p, q => System.Math.Abs(normal * (q - p[a])));
        if (normal.Length == 0 || System.Math.Abs(normal * (p[d] - p[a])) / normal.Length < 1.0) return "flat";
        var inv = System.Globalization.CultureInfo.InvariantCulture;
        var text = new System.Text.StringBuilder("1|" + n + "|" + a + "," + b + "," + c + "," + d + "|");
        string comma = "";
        foreach (int i in new[] { a, b, c, d })
        {
            text.Append(comma).Append(p[i].X.ToString("R", inv)).Append(",").Append(p[i].Y.ToString("R", inv)).Append(",").Append(p[i].Z.ToString("R", inv));
            comma = ",";
        }
        return text.ToString();
    }

    static int Farthest(Rhino.Geometry.Point3d[] points, System.Func<Rhino.Geometry.Point3d, double> measure)
    {
        int best = 0;
        double most = -1;
        for (int i = 0; i < points.Length; i++)
        {
            double v = measure(points[i]);
            if (v > most) { most = v; best = i; }
        }
        return best;
    }
}
'''


def _literal(text: Any) -> str:
    return json.dumps(str(text))            # every JSON escape is a valid C# string escape


def _array(values) -> str:
    return "new string[] { " + ", ".join(map(_literal, values)) + " }" if values else "new string[0]"


def _pairs(values: dict[str, str]) -> str:
    return _array([text for pair in values.items() for text in pair])


def _pose_arguments(pose: dict) -> str:
    values = [float(pose[k]) for k in ("x_mm", "y_mm", "z_mm", "rotation_degrees", "scale")]
    if not all(map(math.isfinite, values)):
        raise ValueError("Placement values must be finite numbers")
    return ", ".join(f"{v!r}d" for v in values)


def record_cs(scene_id: str, entries: dict[str, str]) -> str:
    """C# statement that writes scene record entries ('' removes one)."""
    return f"AlmondScene.Record(doc, {_literal(scene_id)}, {_pairs(entries)});" if entries else ""


def _tag_cs(stamp: dict) -> str:
    """C# expression that tags one object; false when the object is not there."""
    guid, values = _literal(stamp["guid"]), _pairs(stamp["tags"])
    if "reference_pose" in stamp:
        reference = f"AlmondScene.Reference(doc, new Guid({guid}), {_pose_arguments(stamp['reference_pose'])})"
        values += f'.Concat(new[] {{ "{POSE_REF}", {reference} }}).ToArray()'
    return f"AlmondScene.Tag(doc, new Guid({guid}), {values})"


def stamp_script(scene_id: str, entries: dict[str, str], stamps: list[dict], report_path: str, *,
                 document_key: str = "", known_key: str | None = "", bind: bool = False) -> str:
    """C# that writes the scene record and object tags as one undo step, or nothing when the wrong document is open.

    With ``document_key`` only that document is written. Otherwise one that holds the scene or is ``known_key``,
    or any document when ``bind`` is set (a scene no document holds yet). parse_report reads the report file.
    """
    lines = [f"if ({_tag_cs(stamp)}) done++; else failed.Add({_literal(stamp['guid'])});" for stamp in stamps]
    if document_key:
        right = f"AlmondScene.Key(doc) == {_literal(document_key)}"
    elif bind:
        right = "true"
    else:
        right = f"AlmondScene.Key(doc) == {_literal(known_key or '')} || AlmondScene.Holds(doc, {_literal(scene_id)})"
    body = "\n            ".join([record_cs(scene_id, entries), *lines])
    return f"""
using System;
using System.Collections.Generic;
using System.Linq;
using Rhino;

public class Script
{{
    public static List<Guid> Run(RhinoDoc doc)
    {{
        int done = 0;
        var failed = new List<string>();
        bool right = {right};
        if (right)
        {{
            {body}
        }}
        System.IO.File.WriteAllLines({_literal(report_path)}, new[] {{ right ? "saved" : "other_document", AlmondScene.Key(doc),
            string.IsNullOrWhiteSpace(doc.Path) ? "unsaved document" : System.IO.Path.GetFileName(doc.Path),
            done.ToString(), "not_tagged:" + string.Join(",", failed) }});
        return new List<Guid>();
    }}
}}
{HELPER_CS}"""


# What edit_script does besides HELPER_CS. Lengths arrive in mm.
EDIT_CS = r'''
public static class AlmondEdit
{
    static double Mm(Rhino.RhinoDoc doc)
    {
        return Rhino.RhinoMath.UnitScale(doc.ModelUnitSystem, Rhino.UnitSystem.Millimeters);
    }

    static Rhino.DocObjects.RhinoObject Find(Rhino.RhinoDoc doc, string id)
    {
        var o = doc.Objects.FindId(new System.Guid(id));
        return o == null || o.IsDeleted ? null : o;
    }

    // Why nothing may be changed now, or "". The bridge can undo a failed script only when it opened the undo
    // record itself, which Rhino refuses while a command runs (it has its own record) or undo is off.
    public static string Refusal(Rhino.RhinoDoc doc, string documentKey)
    {
        if (AlmondScene.Key(doc) != documentKey) return "other_document";
        if (doc.InCommand(false) > 0) return "busy";
        if (!doc.UndoRecordingIsActive) return "no_undo";
        return "";
    }

    public static bool Registered(Rhino.RhinoDoc doc, string instanceId)
    {
        foreach (var o in doc.Objects)
            if (o.Attributes.GetUserString("almond:instance_id") == instanceId) return true;
        return false;
    }

    static double[] Box(Rhino.Geometry.GeometryBase geometry, double mm)
    {
        var b = geometry.GetBoundingBox(true);
        return new[] { b.Min.X * mm, b.Min.Y * mm, b.Min.Z * mm, b.Max.X * mm, b.Max.Y * mm, b.Max.Z * mm };
    }

    static double[] Values(Rhino.Geometry.Transform t, double mm)
    {
        return new[] { t.M00, t.M01, t.M02, t.M03 * mm, t.M10, t.M11, t.M12, t.M13 * mm, t.M20, t.M21, t.M22, t.M23 * mm };
    }

    static bool Same(double[] a, double[] b)
    {
        for (int i = 0; i < a.Length; i++)
            if (!(System.Math.Abs(a[i] - b[i]) <= (a.Length == 12 && i % 4 != 3 ? 1e-4 : 0.5))) return false;
        return true;
    }

    // Whether the object still stands where it was read: a block by its 12 transform values, anything else by its box.
    public static bool Stands(Rhino.RhinoDoc doc, string id, double[] at)
    {
        var o = Find(doc, id);
        if (o == null) return false;
        var block = o as Rhino.DocObjects.InstanceObject;
        if (at.Length == 12) return block != null && Same(at, Values(block.InstanceXform, Mm(doc)));
        return Same(at, Box(o.Geometry, Mm(doc)));
    }

    // World to world, the top three rows of a 4x4 matrix. Throws unless the object ends up there under its own id.
    public static void Move(Rhino.RhinoDoc doc, string id, double[] m)
    {
        double mm = Mm(doc);
        var t = Rhino.Geometry.Transform.Identity;
        t.M00 = m[0]; t.M01 = m[1]; t.M02 = m[2]; t.M03 = m[3] / mm;
        t.M10 = m[4]; t.M11 = m[5]; t.M12 = m[6]; t.M13 = m[7] / mm;
        t.M20 = m[8]; t.M21 = m[9]; t.M22 = m[10]; t.M23 = m[11] / mm;
        var o = Find(doc, id);
        if (o == null) throw new System.InvalidOperationException("Object " + id + " is gone");
        double[] expected;
        var block = o as Rhino.DocObjects.InstanceObject;
        if (block != null) expected = Values(t * block.InstanceXform, mm);
        else
        {
            var moved = o.Geometry.Duplicate();
            moved.Transform(t);
            expected = Box(moved, mm);
        }
        var result = doc.Objects.Transform(o.Id, t, true);
        if (result != new System.Guid(id) || !Stands(doc, id, expected))
            throw new System.InvalidOperationException("Rhino did not move object " + id + " (is its layer locked?)");
    }

    public static void Remove(Rhino.RhinoDoc doc, string id)
    {
        var o = Find(doc, id);
        if (o == null || !doc.Objects.Delete(o, true, true))
            throw new System.InvalidOperationException("Rhino did not delete object " + id + " (is its layer locked?)");
    }

    public static void Tagged(bool done, string id)
    {
        if (!done) throw new System.InvalidOperationException("Rhino did not tag object " + id);
    }

    // Almond's document user text by key. It is put back by hand after a failure, because it is not certain that
    // undoing a record takes document user text back.
    public static System.Collections.Generic.Dictionary<string, string> Texts(Rhino.RhinoDoc doc)
    {
        var texts = new System.Collections.Generic.Dictionary<string, string>();
        for (int i = 0; i < doc.Strings.Count; i++)
        {
            string key = doc.Strings.GetKey(i);
            if (key != null && key.StartsWith("almond:", System.StringComparison.Ordinal) && key.IndexOf('\\') > 0)
                texts[key] = doc.Strings.GetValue(i) ?? "";
        }
        return texts;
    }

    public static void Restore(Rhino.RhinoDoc doc, System.Collections.Generic.Dictionary<string, string> before)
    {
        var now = Texts(doc);
        foreach (var key in now.Keys)
            if (!before.ContainsKey(key)) doc.Strings.Delete(key.Substring(0, key.IndexOf('\\')), key.Substring(key.IndexOf('\\') + 1));
        foreach (var pair in before)
        {
            string text;
            if (!now.TryGetValue(pair.Key, out text) || text != pair.Value)
                doc.Strings.SetString(pair.Key.Substring(0, pair.Key.IndexOf('\\')), pair.Key.Substring(pair.Key.IndexOf('\\') + 1), pair.Value);
        }
    }
}
'''


def _numbers(values) -> str:
    values = [float(v) for v in values]
    if not all(map(math.isfinite, values)):
        raise ValueError("Placement values must be finite numbers")
    return "new double[] { " + ", ".join(f"{v!r}d" for v in values) + " }"


def edit_script(scene_id: str, document_key: str, report_path: str, *, moves: list[dict], removes: list[dict],
                placements: list[dict], stamps: list[dict], entries: dict[str, str]) -> str:
    """C# that carries out one scene edit as one undo step, or changes nothing.

    ``moves`` and ``removes`` hold a ``guid`` and where it was read (``at``: a block's 12 transform values, else its
    box); moves also the world ``matrix``. ``placements`` hold an ``instance_id``, a ``name`` and the ``source`` of a
    static class with that name whose Place(doc) inserts the item (clean_blocks.placement_class).
    Everything is checked before the first change. After it any failure throws: the bridge then undoes the record.
    The report (parse_report) comes last, so one that says "done" means all of it was done; its object list names
    what had changed when the outcome is "changed".
    """
    guards = [f"if (!AlmondEdit.Stands(doc, {_literal(o['guid'])}, {_numbers(o['at'])})) changed.Add({_literal(o['guid'])});"
              for o in [*moves, *removes]]
    guards += [f"if (AlmondEdit.Registered(doc, {_literal(p['instance_id'])})) changed.Add({_literal(p['instance_id'])});"
               for p in placements]
    steps = [f"AlmondEdit.Remove(doc, {_literal(o['guid'])});" for o in removes]
    steps += [f"AlmondEdit.Move(doc, {_literal(o['guid'])}, {_numbers(o['matrix'])});" for o in moves]
    steps += [f"{p['name']}.Place(doc);" for p in placements]
    steps += [f"AlmondEdit.Tagged({_tag_cs(stamp)}, {_literal(stamp['guid'])});" for stamp in stamps]
    steps += [record_cs(scene_id, entries)] if entries else []
    checked, done = ("\n            ".join(lines) for lines in (guards, steps))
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
    static void Report(RhinoDoc doc, string outcome, List<string> changed)
    {{
        System.IO.File.WriteAllLines({_literal(report_path)}, new[] {{ outcome, AlmondScene.Key(doc),
            string.IsNullOrWhiteSpace(doc.Path) ? "unsaved document" : System.IO.Path.GetFileName(doc.Path),
            "0", "changed:" + string.Join(",", changed) }});
    }}

    public static List<Guid> Run(RhinoDoc doc)
    {{
        var changed = new List<string>();
        string refusal = AlmondEdit.Refusal(doc, {_literal(document_key)});
        if (refusal.Length == 0)
        {{
            {checked}
            if (changed.Count > 0) refusal = "changed";
        }}
        if (refusal.Length > 0)
        {{
            Report(doc, refusal, changed);
            return new List<Guid>();
        }}
        var texts = AlmondEdit.Texts(doc);
        try
        {{
            {done}
            Report(doc, "done", changed);
        }}
        catch
        {{
            AlmondEdit.Restore(doc, texts);
            throw;
        }}
        return new List<Guid>();
    }}
}}
{"".join(p["source"] for p in placements)}
{HELPER_CS}{EDIT_CS}"""


def parse_report(text: str) -> dict:
    """The file stamp_script and edit_script write."""
    lines = text.splitlines()
    if len(lines) < 5:
        raise ValueError("Rhino wrote an incomplete report")
    return {"outcome": lines[0], "document_key": lines[1], "document_name": lines[2], "tagged": int(lines[3]),
            "not_tagged": [g for g in lines[4].partition(":")[2].split(",") if g]}


def placement_cs(guids_cs: str, scene_id: str, row: dict, entries: dict[str, str]) -> str:
    """C# for a placement script that also holds HELPER_CS: tag the objects in ``guids_cs`` (an expression for
    their ids) as the ledger row ``row``, and write the scene record entries."""
    tags = {**instance_tags(scene_id, row), "instance_guid": "@self"}
    return f"foreach (Guid placed in {guids_cs}) AlmondScene.Tag(doc, placed, {_pairs(tags)});\n        {record_cs(scene_id, entries)}"


def reference_cs(guids_cs: str, pose: dict) -> str:
    """C# for a placement script that also holds HELPER_CS: give loose meshes their pose reference."""
    return (f'foreach (Guid placed in {guids_cs}) AlmondScene.Tag(doc, placed, new string[] {{ "{POSE_REF}", '
            f"AlmondScene.Reference(doc, placed, {_pose_arguments(pose)}) }});")
