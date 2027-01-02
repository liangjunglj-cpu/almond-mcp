"""Scene edits that are checked before they happen: a list of typed changes, and the scene as it would be after them.

    view = preview(state, document, edits, get_asset, check)      # changes nothing
    scene_document.edit_script(...)                               # carries out view["script"] as one undo step

The edits are applied to a copy of what scene_document.read_document returned, and scene_document.plan_sync reads
that copy like any document. So a preview follows the same rules as the sync that saves the result, and needs no
geometry of its own. How proposals are kept and committed: docs/scene-sync.md.
"""
from __future__ import annotations

import math
import uuid
from typing import Annotated, Any, Callable, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from . import scene_document as sd

MAX_EDITS = 100
LISTED = 50                     # collisions and outside-room items a reply lists, new ones first

Number = Annotated[float | None, Field(allow_inf_nan=False)]
ABSOLUTE = ("x_mm", "y_mm", "z_mm", "rotation_degrees")
RELATIVE = ("dx_mm", "dy_mm", "dz_mm", "turn_degrees")
FIELDS = {
    "place": ("asset_id", *ABSOLUTE, "room_id", "locked"),
    "move": ("instance_id", *ABSOLUTE, *RELATIVE, "room_id", "locked"),
    "remove": ("instance_id",),
    "assign": ("instance_id", "room_id", "locked"),
}


class SceneEdit(BaseModel):
    """One change to one item."""
    model_config = ConfigDict(extra="forbid")

    action: Literal["place", "move", "remove", "assign"] = Field(
        description="place: add a library asset. move: move and/or turn. remove: delete from Rhino and the scene. "
                    "assign: only set room or lock.")
    instance_id: str = Field("", description="move, remove, assign: the item.")
    asset_id: str = Field("", description="place: a library asset with a clean block.")
    x_mm: Number = Field(None, description="World X of the item's bottom centre. move: leave out to keep it.")
    y_mm: Number = Field(None, description="World Y, as x_mm.")
    z_mm: Number = Field(None, description="World Z of its underside. place: default the floor of room_id, else 0.")
    rotation_degrees: Number = Field(None, description="Rotation about world Z, counter-clockwise.")
    dx_mm: Number = Field(None, description="move: shift along world X instead of x_mm.")
    dy_mm: Number = Field(None, description="move: shift along world Y.")
    dz_mm: Number = Field(None, description="move: shift along world Z.")
    turn_degrees: Number = Field(None, description="move: turn on the spot by this much, counter-clockwise.")
    room_id: str = Field("", description="Room it belongs to, or none. place, move: default the room it then stands in.")
    locked: bool | None = Field(None, description="Lock or unlock it (an item that should stay where it is).")

    def check(self) -> None:
        given = [name for name in self.model_fields_set - {"action"} if getattr(self, name) not in (None, "")]
        if stray := sorted(set(given) - set(FIELDS[self.action])):
            raise ValueError(f"{self.action} takes no {', '.join(stray)}; it takes {', '.join(FIELDS[self.action])}.")
        if self.action == "place":
            missing = [name for name in ("asset_id", "x_mm", "y_mm") if name not in given]
        else:
            missing = [] if self.instance_id else ["instance_id"]
        if missing:
            raise ValueError(f"{self.action} needs {' and '.join(missing)}.")
        if self.action in ("move", "assign") and len(given) == 1:
            raise ValueError(f"{self.action} of {self.instance_id} says nothing to change.")
        for absolute, relative in zip(ABSOLUTE, RELATIVE):
            if absolute in given and relative in given:
                raise ValueError(f"{self.instance_id}: give {absolute} or {relative}, not both.")


def read_edits(edits: list) -> list[dict]:
    """Checked edits as they are kept with the proposal; each placement gets the id of its item to be."""
    if not 1 <= len(edits) <= MAX_EDITS:
        raise ValueError(f"A proposal holds 1 to {MAX_EDITS} edits.")
    out = []
    for edit in edits:
        edit = SceneEdit.model_validate(edit)
        edit.check()
        kept = edit.model_dump(exclude_defaults=True)
        if edit.action == "place":
            kept["instance_id"] = f"instance_{uuid.uuid4().hex[:12]}"
        out.append(kept)
    return out


def _target(edit: dict, pose: dict) -> dict:
    """The pose an item has after a move."""
    new = dict(pose)
    for absolute, relative in zip(ABSOLUTE, RELATIVE):
        new[absolute] = edit[absolute] if absolute in edit else pose[absolute] + edit.get(relative, 0.0)
    new["rotation_degrees"] %= 360.0
    return new


def _between(old: dict, new: dict) -> np.ndarray:
    """World to world, 3x4 (mm): turns an item about its own vertical axis and shifts it. It is applied to the
    object as it is, so a mirrored, tilted or stretched one keeps its shape."""
    angle = math.radians(new["rotation_degrees"] - old["rotation_degrees"])
    c, s = math.cos(angle), math.sin(angle)
    turn = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])
    at, to = (np.array([pose[k] for k in ("x_mm", "y_mm", "z_mm")]) for pose in (old, new))
    return np.hstack([turn, (to - turn @ at)[:, None]])


def _moved(obj: dict, matrix: np.ndarray, asset: dict, differs: bool) -> dict:
    """A document object after ``matrix``. Its new box comes from the library size where that is what it has:
    turning the old world box instead would make it too large."""
    def through(points) -> np.ndarray:
        return np.asarray(points, dtype=float).reshape(-1, 3) @ matrix[:, :3].T + matrix[:, 3]

    new = dict(obj)
    if obj["transform"] is not None:
        new["transform"] = (matrix @ np.vstack([np.reshape(obj["transform"], (3, 4)), [0, 0, 0, 1]])).ravel().tolist()
    if obj["ref_points_mm"]:
        new["ref_points_mm"] = through(obj["ref_points_mm"]).ravel().tolist()
    placed = np.reshape(new["transform"], (3, 4)) if new["transform"] is not None else sd._reference_matrix(new)
    new["bounds_mm"] = (sd.world_box(obj["bounds_mm"], matrix) if placed is None or differs
                        else sd.world_box(sd._local_box(asset), placed))
    return new


def preview(state: dict, document: dict, edits: list[dict], get_asset: sd.GetAsset,
            check: Callable[[dict], dict]) -> dict[str, Any]:
    """What the edits (read_edits) lead to, starting from the document as it is now. Changes nothing.

    ``check`` is AlmondStore.validate_scene for a plan. ValueError says which edit cannot be done.
    """
    scene_id = state["scene_id"]
    before = sd.plan_sync(state, document, get_asset)
    rows, rooms = before["layout"]["instances"], before["layout"]["rooms"]
    objects = {o["id"]: o for o in document["objects"]}
    record = dict(document["scenes"].get(scene_id, {}))
    decided: dict[str, dict] = {}
    poses: dict[str, dict] = {}                  # items that are moved or placed
    placing: dict[str, dict] = {}
    actions: dict[str, list[str]] = {}

    for edit in edits:
        action, instance_id = edit["action"], edit["instance_id"]
        room_id = edit.get("room_id")
        if room_id not in (None, sd.NONE) and room_id not in rooms:
            raise ValueError(f"Unknown room_id {room_id}. Rooms of this scene: "
                             + (", ".join(f"{i} ({r['name']})" for i, r in rooms.items()) or "none") + ".")
        if action == "place":
            if get_asset(edit["asset_id"]) is None:
                raise ValueError(f"Unknown asset_id {edit['asset_id']}.")
            floor = rooms[room_id]["bounds_mm"][2] if room_id in rooms else 0.0
            placing[instance_id] = edit
            poses[instance_id] = sd._tidy({"z_mm": floor, "rotation_degrees": 0.0, "scale": 1.0,
                                           **{k: edit[k] for k in ABSOLUTE if k in edit}})
        elif instance_id not in rows:
            raise ValueError(f"Unknown instance_id {instance_id}: not in this scene as the open document has it.")
        elif decided.get(instance_id, {}).get("removed"):
            raise ValueError(f"{instance_id} is removed earlier in this proposal.")
        row, seen = rows.get(instance_id), before["placed"].get(instance_id)
        if row and row["guids"] and seen is None:
            raise ValueError(f"{instance_id} cannot be edited: it is inside a block made in Rhino, or Rhino has no valid "
                             "geometry for it.")
        if action in ("move", "remove") and row and any(objects[g]["locked"] for g in row["guids"]):
            raise ValueError(f"{instance_id} is locked in Rhino. Unlock the object there first.")
        if action == "move":
            old = poses.get(instance_id) or (seen or row)["pose"]
            poses[instance_id] = _target(edit, old)
            if seen and not seen["has_transform"] and poses[instance_id]["rotation_degrees"] != seen["pose"]["rotation_degrees"]:
                raise ValueError(f"{instance_id} is a loose mesh whose rotation cannot be read, so it can be moved but not turned. "
                                 "If it was never synced, call sync_scene first.")
        if action == "remove":
            decided[instance_id] = {"removed": True}
            poses.pop(instance_id, None)
        else:
            choice = decided.setdefault(instance_id, {})
            if room_id:
                choice["room_id"] = None if room_id == sd.NONE else room_id
            if edit.get("locked") is not None:
                choice["locked"] = edit["locked"]
        actions.setdefault(instance_id, []).append(action)

    moves, removes, entries = [], [], {}
    for instance_id in actions:
        if instance_id in placing:
            objects.update(_placed(scene_id, placing[instance_id], poses[instance_id], get_asset))
            continue
        row, gone = rows[instance_id], decided[instance_id].get("removed")
        if not row["guids"]:                                # planned: it exists only as an entry of the scene record
            entry = {f"planned:{instance_id}": ""} if gone else _planned(
                {**row, "pose": poses.get(instance_id, row["pose"])}, rooms, decided[instance_id], get_asset)
            entries.update(entry)
            record.update(entry)
            continue
        seen = before["placed"][instance_id]
        matrix = _between(seen["pose"], poses[instance_id]) if instance_id in poses else None
        for guid in row["guids"]:
            obj = objects[guid]
            at = {"guid": guid, "at": obj["transform"] or obj["bounds_mm"]}
            if gone:
                removes.append(at)
                del objects[guid]
            elif matrix is not None and not np.allclose(matrix, np.eye(3, 4), atol=1e-9):
                moves.append({**at, "matrix": matrix.ravel().tolist()})
                objects[guid] = _moved(obj, matrix, get_asset(row["asset_id"]), "differs_from_library" in seen["shape"])

    record = {k: v for k, v in record.items() if v}
    edited = {**document, "objects": list(objects.values()),
              "scenes": {**document["scenes"], scene_id: record} if record else document["scenes"]}
    after = sd.plan_sync(state, edited, get_asset, decided)
    there = {o["id"] for o in document["objects"]}
    new_rows, check_before = after["layout"]["instances"], check(before)
    return {
        "actions": actions, "items": items(actions, before, after),
        "locked": [i for i in actions if i in rows and rows[i]["locked"]],
        "check": compare_checks(check_before, check(after)), "check_before": check_before,
        # what a commit compares, to know that the edited items are still the ones the proposal was made for
        "edited": {i: _state_of(rows[i], before["placed"].get(i)) for i in actions if i in rows},
        "decided": decided, "before": before, "after": after,
        "script": {"moves": moves, "removes": removes, "placements": [new_rows[i] for i in placing],
                   "stamps": [s for s in after["stamps"] if s["guid"] in there], "entries": {**entries, **after["entries"]}},
    }


def _placed(scene_id: str, edit: dict, pose: dict, get_asset: sd.GetAsset) -> dict[str, dict]:
    """The document object a placement will make, under an id of its own until Rhino gives it one."""
    guid, matrix = str(uuid.uuid4()), sd.matrix_of(pose)
    row = {"instance_id": edit["instance_id"], "asset_id": edit["asset_id"], "locked": edit.get("locked", False),
           "room_id": edit.get("room_id")}
    tags = {**sd.instance_tags(scene_id, row), "instance_guid": guid}
    if row["room_id"] is None:
        del tags["room_id"]                                 # plan_sync then takes the room it stands in
    return {guid: {"id": guid, "kind": "InstanceReference", "transform": matrix.ravel().tolist(), "tags": tags,
                   "bounds_mm": sd.world_box(sd._local_box(get_asset(edit["asset_id"])), matrix),
                   "ref_points_mm": None, "visible": True, "locked": False}}


def _planned(row: dict, rooms: dict, choice: dict, get_asset: sd.GetAsset) -> dict[str, str]:
    bounds = sd.world_box(sd._local_box(get_asset(row["asset_id"])), sd.matrix_of(row["pose"]))
    room_id = sd.room_after_move(rooms, row["room_id"] if row["room_id"] in rooms else None, bounds)
    return sd.planned_entry({**row, "room_id": room_id, **choice, "pose": sd._tidy(row["pose"])})


def items(actions: dict[str, list[str]], before: dict, after: dict) -> list[dict]:
    """The edited items under two plan_sync plans, for a reply."""
    return [_item(i, done, before["layout"]["instances"].get(i), after["layout"]["instances"].get(i), before, after)
            for i, done in actions.items()]


def _item(instance_id: str, actions: list[str], old: dict | None, new: dict | None, before: dict, after: dict) -> dict:
    def pose(row: dict, plan: dict) -> dict:
        return sd._brief((plan["placed"].get(instance_id) or row)["pose"])

    row = new or old
    out = {"instance_id": instance_id, "asset_id": row["asset_id"], "actions": actions}
    if old:
        out["from"] = pose(old, before)
    if new:
        shape = {k: v for k, v in after["placed"].get(instance_id, {}).get("shape", {}).items() if k != "rotation_assumed"}
        out.update(to=pose(new, after), bounds_mm=[round(v, 1) for v in new["bounds_mm"]], room_id=new["room_id"],
                   locked=new["locked"], **({"shape": shape} if shape else {}), **({} if new["guids"] else {"planned": True}))
    if old and new and old["room_id"] != new["room_id"]:
        out["room_before"] = old["room_id"]
    return out


def _state_of(row: dict, seen: dict | None) -> dict:
    return {"asset_id": row["asset_id"], "room_id": row["room_id"], "locked": row["locked"], "guids": sorted(row["guids"]),
            "pose": (seen or row)["pose"], "shape": (seen or {}).get("shape", {}), "bounds_mm": row["bounds_mm"]}


def changed_items(then: dict[str, dict], now: dict[str, dict]) -> list[str]:
    """Edited items that are not as they were when the proposal was made; smaller differences are round-off."""
    def same(a: dict, b: dict) -> bool:
        return (all(a[k] == b[k] for k in ("asset_id", "room_id", "locked", "guids", "shape")) and sd.same_pose(a["pose"], b["pose"])
                and max(abs(p - q) for p, q in zip(a["bounds_mm"], b["bounds_mm"])) <= sd.BOUNDS_MM)

    return sorted(i for i in then if i not in now or not same(then[i], now[i]))


def compare_checks(before: dict, after: dict) -> dict:
    """The check of the layout after an edit, each finding marked new or not, and the collisions that went away."""
    def pair(c: dict) -> tuple:
        return tuple(sorted(c["instances"]))

    def outside(o: dict) -> tuple:
        return o["instance_id"], o["room_id"]

    had, was_outside = {pair(c) for c in before["collisions"]}, {outside(o) for o in before["outside_room"]}
    # In an order of their own: the check lists them by ledger row, which a sync in between can change.
    collisions = []
    for c in after["collisions"]:
        instances, assets = zip(*sorted(zip(c["instances"], c["assets"])))
        collisions.append({"instances": list(instances), "assets": list(assets), "new": pair(c) not in had})
    out = [{**o, "new": outside(o) not in was_outside} for o in after["outside_room"]]
    return {
        "collisions": sorted(collisions, key=lambda c: (not c["new"], c["instances"])),
        "outside_room": sorted(out, key=lambda o: (not o["new"], o["instance_id"])),
        "resolved_collisions": sorted(map(list, had - {pair(c) for c in after["collisions"]})),
    }


def check_report(check: dict) -> dict:
    """The part of a reply that says what collides and what stands outside its room."""
    new = [c for c in check["collisions"] if c["new"]]
    return {
        "passed": not check["collisions"] and not check["outside_room"],
        "collision_count": len(check["collisions"]), "new_collision_count": len(new),
        "outside_room_count": len(check["outside_room"]), "new_outside_room_count": sum(o["new"] for o in check["outside_room"]),
        "collisions": check["collisions"][:max(LISTED, len(new))], "outside_room": check["outside_room"][:LISTED],
        **({"resolved_collisions": check["resolved_collisions"][:LISTED]} if check["resolved_collisions"] else {}),
    }
