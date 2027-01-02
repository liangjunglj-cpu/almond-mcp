"""A stand-in for the Rhino side of the bridge: objects with real transforms, tags and document user text.

It answers the requests the scene ledger uses and carries out the generated tag scripts by reading their literal
arguments, so the tests cover what is written and not only that something was sent. The C# itself is compiled
against RhinoCommon by tools/check_clean_block_scripts.py.
"""
import copy
import json
import re
import uuid
from pathlib import Path

import numpy as np

from almond_mcp import scene_document as sd

STRING = r'"(?:[^"\\]|\\.)*"'
TAG = re.compile(rf"Tag\(doc, new Guid\(({STRING})\), (new string\[[^\n]*?)"
                 rf"(?:\.Concat\([^\n]*?Reference\(doc, new Guid\({STRING}\), ([^)]*)\)[^\n]*)?\)\) done")


NUMBERS = r"new double\[\] \{ ([^}]*) \}"
EDIT_STEP = re.compile(rf"(?:AlmondEdit\.(Remove|Move)\(doc, ({STRING})(?:, {NUMBERS})?\)|AlmondEdit\.(Tagged)\((.*), {STRING}\)"
                       rf"|(Placement\d+)\.Place\(doc\)|AlmondScene\.(Record)\(doc, .*\));")


def numbers(text):
    return [float(v.strip(" d")) for v in text.split(",")]


def new_id():
    return str(uuid.uuid4())


def strings(text):
    return [json.loads(s) for s in re.findall(STRING, text)]


def main_class(script):
    return script.partition("public static class AlmondScene")[0]


class FakeRhino:
    def __init__(self, key="file:c:\\work\\flat.3dm", units="Millimeters", scale=1.0, older=False):
        self.key, self.units, self.scale, self.older = key, units, scale, older
        self.objects, self.rooms, self.strings = {}, [], {}
        self.nested, self.requests, self.writes = [], [], 0
        self.answers = True
        self.unreadable = set()          # ids Rhino has, but without a valid bounding box
        self.undo_steps = []             # what Undo goes back to, newest last
        self.busy = False                # a command is running
        self.boxes = {}                  # asset_id -> box of the block a placement script makes
        self.fail_at = None              # the step of a scene edit that throws, counted from 0
        self.rolls_back = True           # whether the bridge manages to undo a script that threw
        self.layer_locked = set()        # ids Rhino refuses to change

    @property
    def name(self):
        return self.key.rsplit("\\", 1)[-1] if self.key.startswith("file:") else "unsaved document"

    # what a person does in Rhino

    def block(self, box, x, y, z=0.0, rotation=0.0, scale=1.0, tags=None, guid=None):
        guid = guid or new_id()
        matrix = sd.matrix_of({"x_mm": x, "y_mm": y, "z_mm": z, "rotation_degrees": rotation, "scale": scale})
        self.objects[guid] = {"kind": "InstanceReference", "box": box, "matrix": matrix, "tags": dict(tags or {}),
                              "visible": True, "locked": False}
        return guid

    def mesh(self, box, x, y, z=0.0, rotation=0.0, tags=None):
        guid = self.block(box, x, y, z, rotation, tags=tags)
        self.objects[guid]["kind"] = "Mesh"
        return guid

    def transform(self, guid, linear=None, shift=(0, 0, 0)):
        """World to world: linear about the origin, then a shift in mm."""
        matrix = (np.eye(3) if linear is None else np.array(linear, dtype=float)) @ self.objects[guid]["matrix"]
        matrix[:, 3] += shift
        self.objects[guid]["matrix"] = matrix

    def copy(self, guid, shift=(0, 0, 0), to=None):
        """A copy gets a new id, but an object pasted into another document keeps its own when it is free there."""
        target, source = to or self, self.objects[guid]
        copied = new_id() if guid in target.objects else guid
        target.objects[copied] = {**source, "matrix": source["matrix"].copy(), "tags": dict(source["tags"])}
        target.transform(copied, shift=shift)
        return copied

    def tags(self, guid):
        return self.objects[guid]["tags"]

    def state(self):
        return copy.deepcopy((self.objects, self.strings))

    def undo(self):
        self.objects, self.strings = self.undo_steps.pop()

    # the bridge

    def send(self, payload, timeout=60.0):
        if not self.answers:
            raise ConnectionRefusedError
        request = json.loads(payload)
        self.requests.append(request["type"])
        handler = getattr(self, "_" + request["type"], None)
        if handler is None or self.older and request["type"] == "scene_state":
            return json.dumps({"status": "error", "code": "refused", "message": f"Unknown request type '{request['type']}'."})
        return json.dumps(handler(request))

    @staticmethod
    def _points(o):
        """Four vertices that span the object, in world mm."""
        b = o["box"]
        local = np.array([[b[0], b[1], b[2]], [b[3], b[4], b[2]], [b[3], b[1], b[5]], [b[0], b[4], b[5]]], dtype=float)
        return local @ o["matrix"][:, :3].T + o["matrix"][:, 3]

    def _object(self, guid, o):
        referenced = o["kind"] == "Mesh" and o["tags"].get("almond:pose_ref", "flat") != "flat"
        return {"id": guid, "kind": o["kind"], "bounds_mm": sd.world_box(o["box"], o["matrix"]), "metadata": o["tags"],
                "transform": o["matrix"].ravel().tolist() if o["kind"] == "InstanceReference" else None,
                "visible": o["visible"], "locked": o["locked"],
                "ref_points_mm": self._points(o).ravel().tolist() if referenced else None}

    def _scene_state(self, request):
        tracked = {g: o for g, o in self.objects.items() if g not in self.unreadable and (g in request["guids"] or
                   {"asset_id", "scene_id", "instance_id"} & set(sd._tags(o["tags"])))}
        return {"status": "ok", "schema": 1, "document_key": self.key, "document_name": self.name, "units": self.units,
                "unit_scale_to_mm": self.scale, "objects": [self._object(g, o) for g, o in tracked.items()],
                "room_objects": self.rooms, "record": dict(self.strings), "nested_instance_ids": self.nested,
                "unreadable_ids": sorted(self.unreadable),
                "missing_ids": [g for g in request["guids"] if g not in self.objects]}

    def _asset_placements(self, request):
        return {"status": "ok", "placements": [{"id": g} for g, o in self.objects.items() if "asset_id" in sd._tags(o["tags"])
                                               and (o["visible"] or request["include_hidden"])]}

    def _scene_inventory(self, request):
        found = [self._object(g, self.objects[g]) for g in request["guids"] if g in self.objects]
        for o in found:
            o.pop("ref_points_mm")
            o.update(name="", quantities={}, geometry_crc="0")
        return {"status": "ok", "schema": 1, "complete": True, "document_key": self.key, "units": self.units,
                "unit_scale_to_mm": self.scale, "requested_ids": request["guids"], "objects": found,
                "missing_ids": [g for g in request["guids"] if g not in self.objects]}

    def _execute(self, request):
        script = main_class(request["script"])
        if "AlmondEdit.Refusal(" in script:
            return self._edit(script)
        self.undo_steps.append(self.state())
        right = re.search(r"bool right = (.*);", script).group(1)
        holds = re.search(rf"Holds\(doc, ({STRING})\)", right)
        allowed = right == "true" or f"Key(doc) == {json.dumps(self.key)}" in right or bool(holds and self._holds(json.loads(holds[1])))
        done, failed = 0, []
        if allowed:
            self.writes += 1
            self.record(script)
            for guid, pairs, pose in TAG.findall(script):
                guid = json.loads(guid)
                if guid not in self.objects:
                    failed.append(guid)
                    continue
                done += 1
                self.tag(guid, strings(pairs))
                if pose:
                    self.tag(guid, ["pose_ref", self.reference(guid, [float(v.strip(" d")) for v in pose.split(",")])])
        report = ["saved" if allowed else "other_document", self.key, self.name, str(done), "not_tagged:" + ",".join(failed)]
        path = json.loads(re.search(rf"WriteAllLines\(({STRING})", script).group(1))
        Path(path).write_text("\n".join(report) + "\n", encoding="utf-8")
        return {"status": "success", "guids": []}

    def _edit(self, script):
        """scene_document.edit_script: one undo step, or an exception that the bridge rolls back."""
        run, *classes = script.partition("public static List<Guid> Run(")[2].split("public static class ")
        blocks = {text.partition("\n")[0].strip(): text for text in classes}
        key = json.loads(re.search(rf"Refusal\(doc, ({STRING})\)", run)[1])
        path = json.loads(re.search(rf"WriteAllLines\(({STRING})", script)[1])
        changed = [json.loads(g) for g, at in re.findall(rf"!AlmondEdit\.Stands\(doc, ({STRING}), {NUMBERS}\)", run)
                   if not self._stands(json.loads(g), numbers(at))]
        changed += [json.loads(i) for i in re.findall(rf"AlmondEdit\.Registered\(doc, ({STRING})\)", run)
                    if any(o["tags"].get("almond:instance_id") == json.loads(i) for o in self.objects.values())]
        outcome = "other_document" if key != self.key else "busy" if self.busy else "changed" if changed else "done"
        if outcome == "done":
            before = self.state()
            steps = [line.strip() for line in run.partition("try")[2].partition("Report(")[0].splitlines() if line.strip(" {")]
            try:
                for n, step in enumerate(steps):
                    if n == self.fail_at:
                        raise RuntimeError("expected failure")
                    self._edit_step(step, blocks)
            except RuntimeError as exc:
                if self.rolls_back:
                    self.objects, self.strings = before
                return {"status": "runtime_error", "message": str(exc), "guids": []}
            self.undo_steps.append(before)
            self.writes += 1
        Path(path).write_text("\n".join([outcome, self.key, self.name, "0", "changed:" + ",".join(changed)]) + "\n", encoding="utf-8")
        return {"status": "success", "guids": []}

    def _stands(self, guid, at):
        if guid not in self.objects:
            return False
        o = self.objects[guid]
        return np.allclose(o["matrix"].ravel() if len(at) == 12 else sd.world_box(o["box"], o["matrix"]), at, rtol=0, atol=0.5)

    def _edit_step(self, step, blocks):
        match = EDIT_STEP.fullmatch(step)
        assert match, f"a step this stand-in does not know: {step}"
        action, guid, matrix, tagged, tag, placement, record = match.groups()
        if action:
            guid = json.loads(guid)
            if guid not in self.objects or guid in self.layer_locked:
                raise RuntimeError(f"Rhino did not {action.lower()} object {guid}")
            if action == "Remove":
                del self.objects[guid]
            else:
                matrix = np.reshape(numbers(matrix), (3, 4))
                self.transform(guid, matrix[:, :3], matrix[:, 3])
        elif tagged:
            [(guid, pairs, pose)] = TAG.findall(f"if ({tag}) done")
            self.tag(json.loads(guid), strings(pairs))
            if pose:
                self.tag(json.loads(guid), ["pose_ref", self.reference(json.loads(guid), numbers(pose))])
        elif placement:
            self._place(blocks[placement])
        else:
            self.record(step)

    def _place(self, source):
        """A clean_blocks placement class: where it inserts which asset, and the tags it gives it."""
        asset_id = re.search(r'@"almond:asset_id", @"([^"]+)"', source)[1]
        x, y, z = (float(v) for v in re.search(r"new Point3d\(([-\d.e]+) \* k, ([-\d.e]+) \* k, ([-\d.e]+) \* k\);", source).groups())
        turn = float(re.search(r"Transform\.Rotation\(RhinoMath\.ToRadians\(([-\d.e]+)\), Vector3d\.ZAxis, insert\)", source)[1])
        guid = self.block(self.boxes[asset_id], x, y, z, turn, tags={"almond:asset_id": asset_id})
        self.tag(guid, strings(re.search(r"AlmondScene\.Tag\(doc, placed, (.*)\);", source)[1]))
        report = re.search(r'File\.WriteAllText\(@"([^"]+)"', source)[1]
        Path(report).write_text(json.dumps({"instance": guid}), encoding="utf-8")

    def _holds(self, scene_id):
        return any(k.startswith(f"almond:scene:{scene_id}\\") for k in self.strings)

    def record(self, script):
        for scene_id, pairs in re.findall(rf"AlmondScene\.Record\(doc, ({STRING}), (.*)\);", script):
            values = strings(pairs)
            for entry, text in zip(values[::2], values[1::2]):
                key = f"almond:scene:{json.loads(scene_id)}\\{entry}"
                self.strings.pop(key, None)
                if text:
                    self.strings[key] = text

    def tag(self, guid, values):
        for name, value in zip(values[::2], values[1::2]):
            self.objects[guid]["tags"].pop(f"almond:{name}", None)
            if value:
                self.objects[guid]["tags"][f"almond:{name}"] = guid if value == "@self" else value

    def reference(self, guid, pose):
        matrix = sd.matrix_of(dict(zip(("x_mm", "y_mm", "z_mm", "rotation_degrees", "scale"), pose)))
        local = (self._points(self.objects[guid]) - matrix[:, 3]) @ np.linalg.inv(matrix[:, :3]).T
        return "1|4|0,1,2,3|" + ",".join(repr(float(v)) for v in local.ravel())
