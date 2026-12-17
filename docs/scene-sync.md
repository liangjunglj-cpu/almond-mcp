# The scene lives in the Rhino document

A scene (rooms, furniture, planned items) is kept in the `.3dm`. The local SQLite
ledger is an index of it that `sync_scene` can rebuild. Code:
`almond_mcp/scene_document.py` (reading, comparing, scripts),
`RhinoAlmondBridge/SceneState.cs` (the read-only request),
`AlmondStore.apply_document_plan` (saving).

## What is in the document

**On each placed object**, as object user text:

| Key | Value |
| --- | --- |
| `almond:scene_id` | the scene; `none` = deliberately in no scene |
| `almond:instance_id` | the ledger row |
| `almond:instance_guid` | the object's own Rhino id when it was tagged. Rhino gives a copy a new id but keeps its user text, so a mismatch marks a copy, on any computer |
| `almond:asset_id` | the library asset (older objects may have `Almond.AssetId`) |
| `almond:room_id` | the room, or `none` |
| `almond:locked` | `true` or `false` |
| `almond:pose_ref` | loose meshes only: `1\|vertex count\|four vertex indices\|their 12 coordinates in the asset's frame (mm)`, or `flat` if the mesh has no volume |

Position, rotation and scale are not stored. A block has its transform; for a loose
mesh the transform follows from where its four reference vertices are now.

**In the document user text**, section `almond:scene:<scene_id>`, one JSON entry each:

| Entry | Value |
| --- | --- |
| `scene` | `{"schema": 1, "name", "units"}` |
| `room:<room_id>` | `{"name", "bounds_mm": [min x, y, z, max x, y, z]}` |
| `planned:<instance_id>` | an item without a Rhino object: asset, room, locked and pose in mm |

Rooms drawn in Rhino and marked with `define_room` (`almond:room`) are rooms of the
scene too, as their bounding box. They are their own record, so they get no entry.
One with the same name as a scene room sets that room's bounds.

All lengths are physical mm in every unit system. A document without one is refused.

## Which side wins

The document wins, with one exception: a ledger edit made while the document was out
of reach (Rhino closed, or another file open) is noted as pending. It wins at the next
sync, which writes it to the document.

| In Rhino | `sync_scene` |
| --- | --- |
| moved, turned, scaled | `moved`; pose and bounds from the object. Now in another room, it belongs to that room |
| deleted | `removed`; the row goes, and is kept in the revision record |
| copied | `copied`; the copy gets its own id, the original keeps its id wherever each stands |
| original deleted, copy kept | the copy takes over the id |
| mirrored, tilted, unevenly scaled | kept, with `shape` saying so; the box checked is the real one |
| hidden or locked | still in the scene; hidden items are listed |
| grouped into a block made in Rhino | kept at its last known place, with a note |
| planned, never drawn | kept; linked when the same asset is placed there (within 10 mm) |
| pasted from another scene's file | `added` with a new id |
| placed by an older version (asset id only) | `added`; for a scene made before 0.9, matched to the nearest registered item of the same asset, with a note when that was a guess |
| asset not in this computer's library | listed, not tracked |
| scene unknown to this computer | created from the document with the same ids |

Every sync that changes rows writes one `sync_document` revision with the differences
and each changed row as it was. Nothing is written when nothing differs.

Two files saved from one scene share its id. Each is checked as it is; the ledger
follows the one synced last and names it.

## Reading, checking, writing

- `validate_scene_layout` changes nothing. If Rhino answers and the open document is
  the scene's, it checks the furniture as it stands (`checked: "open_document"`) and
  says whether the ledger matches. Otherwise it checks the ledger (`"ledger_only"`)
  and gives the reason, the last synced document and a warning.
- `sync_scene` saves the differences to the ledger and the missing tags and entries to
  the document, in one undo step. `dry_run=True` only lists them.
- Placing or registering with a `scene_id`, and editing or removing rooms and items,
  tag the document in the same call. A document that is not the scene's is never written.
- `capture_scene_metadata_snapshot` baselines are never changed by any of this.

Scenes made before 0.9 have no known document. Open it and call
`sync_scene(scene_id)` once; until then nothing is written to any file for them.

With an almondbridge older than 0.9, objects are read through `asset_placements` and
`scene_inventory`. Rooms and planned items in the document cannot be read then (the
ledger's are used, and the reply says so), and neither can loose-mesh transforms (moves
are followed from the bounds, turns are estimated).

## Using it from Python

```python
from almond_mcp import scene_document

state = store.scene_state(scene_id)
guids = [g for row in state["instances"].values() for g in row["guids"]]
document = scene_document.read_document(send, guids)        # DocumentUnavailable says why not
if scene_document.holds(state, document) is not False:
    plan = scene_document.plan_sync(state, document, store.get_asset)
    store.validate_scene(scene_id, plan=plan)               # as drawn, nothing saved
    store.apply_document_plan(plan)                         # saved, with a revision
```

`send(payload_bytes, timeout=seconds)` is the bridge transport. In the server,
`_read_open_document(guids)` does the reading and `_save_to_document(...)` runs the tag
script.

## Limits

- Rooms and furniture are checked as boxes.
- Furniture inside the user's own blocks is not followed when that block moves.
- Asset loads from a scene (`asset_loads` with `scene_id` in `validate_structure`) read
  the stored ledger: sync first.

## Smoke test in Rhino before a release

The test suite uses a stand-in for Rhino. `tests/script_executor_undo` starts a real
Rhino in-process, which loads the installed almondbridge and takes over port 5000 and
the session token, so run neither it nor this list beside a working session. Use a new
document in mm with the release build of almondbridge.

1. Create a scene and a room, place one clean block and one generated asset with
   `scene_id` and `room_id`. `DocumentText` shows the entries, the object's Attribute
   User Text the tags. One `Undo` per call takes back the placement and its tags; note
   whether it also takes back the document entries, then `sync_scene` repairs the rest.
2. `validate_scene_layout` says `open_document` and `ledger_matches_document: true`.
   The document is not marked as modified by it.
3. Move one item, rotate the other by 30 degrees. `sync_scene(dry_run=True)`, then
   `sync_scene`: the reported poses match Rhino's.
4. Copy both, mirror one copy, scale another unevenly. Two copies are reported, with
   `shape`; the originals keep their ids. Repeat for the loose mesh.
5. Delete one item, hide one, lock one (and lock a layer). One is removed, two are
   kept, and the tags were written to the locked and hidden objects.
6. Save, close, reopen, `sync_scene`: in sync, and no write.
7. With `RHINO_MCP_STATE_DB` pointing to a new file, `sync_scene()` rebuilds the scene
   with the same ids.
8. Copy an item into a second document that has its own scene: `added`, `pasted_from`.
9. With the second document open, sync the first scene: refused, nothing written.
10. Repeat 1 to 3 in a document in metres and one in feet.
11. Place a block with SubD parts (a sofa): `validate_scene_layout` reports no
    `differs_from_library`.
12. With the 0.8 almondbridge: moves, copies and deletions are followed, and the reply
    says rooms cannot be read.
