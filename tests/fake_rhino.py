"""A stand-in for the Rhino side of the bridge: objects with real transforms, tags and document user text.

It answers the requests the scene ledger uses and carries out the generated tag scripts by reading their literal
arguments, so the tests cover what is written and not only that something was sent. The C# itself is compiled
against RhinoCommon by tools/check_clean_block_scripts.py.
"""
import json
import re
import uuid
from pathlib import Path

import numpy as np

from almond_mcp import scene_document as sd

STRING = r'"(?:[^"\\]|\\.)*"'
TAG = re.compile(rf"Tag\(doc, new Guid\(({STRING})\), (new string\[[^\n]*?)"
                 rf"(?:\.Concat\([^\n]*?Reference\(doc, new Guid\({STRING}\), ([^)]*)\)[^\n]*)?\)\) done")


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
        target, copied, source = to or self, new_id(), self.objects[guid]
        target.objects[copied] = {**source, "matrix": source["matrix"].copy(), "tags": dict(source["tags"])}
        target.transform(copied, shift=shift)
        return copied

    def tags(self, guid):
        return self.objects[guid]["tags"]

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

    def _holds(self, scene_id):
        return (any(k.startswith(f"almond:scene:{scene_id}\\") for k in self.strings)
                or any(o["tags"].get("almond:scene_id") == scene_id for o in self.objects.values()))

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
