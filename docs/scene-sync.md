# The scene lives in the Rhino document

A scene (rooms, furniture, planned items) is kept in the `.3dm`. The local SQLite
ledger is an index of it that `sync_scene` can rebuild. Code:
`almond_mcp/scene_document.py` (reading, comparing, scripts), `almond_mcp/scene_edit.py` (proposed edits),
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
| pasted from another scene's file | `added` with a new id and `pasted_from`; the scene it came from is not touched |
| placed by an older version (asset id only) | `added`; for a scene made before 0.9, matched to the nearest registered item of the same asset, with a note when that was a guess |
| asset not in this computer's library | listed, not tracked |
| scene unknown to this computer | created from the document with the same ids |

Every sync that changes rows writes one `sync_document` revision with the differences
and each changed row as it was. Nothing is written when nothing differs.

A document is a scene's document when it has the scene's record, or is the file the ledger last read. Objects do not
decide that: pasted into another document they keep their tags and usually their Rhino id. Only for a scene that no
document is known for yet, and with an almondbridge older than 0.9 (which cannot show the record), do they count.
With such a bridge, do not sync a scene while another document with objects pasted from it is open.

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

## Editing a scene: propose, then commit

`propose_scene_edit(scene_id, edits)` takes up to 100 typed changes and returns what the scene would be like after
them, before anything changes. `commit_scene_edit(proposal_id)` does all of them as one undo step, or none.

| `action` | What it takes |
| --- | --- |
| `place` | `asset_id`, `x_mm`, `y_mm`; optional `z_mm` (default: the floor of `room_id`, else 0), `rotation_degrees`, `room_id`, `locked` |
| `move` | `instance_id` and any of `x_mm`, `y_mm`, `z_mm`, `rotation_degrees`, or relative `dx_mm`, `dy_mm`, `dz_mm`, `turn_degrees`; optional `room_id`, `locked` |
| `remove` | `instance_id`: deletes the Rhino object too (`remove_scene_instance` only takes it out of the scene) |
| `assign` | `instance_id` and `room_id` (`none` for no room) or `locked` |

`get_design_scene(scene_id, list_items=True)` gives the ids. An item turns about the vertical axis through its
insertion point and is transformed as it is, so a mirrored, tilted or stretched one keeps its shape. Planned items can
be edited too. Without a `room_id` a moved or placed item belongs to the room it then stands in.

**The proposal** starts from the open document as it stands, including moves nobody synced yet (`unsynced_changes`).
The edits are applied to a copy of what was read, and that copy goes through `plan_sync` and `validate_scene` like a
document, so preview and result follow the same rules. The reply has each item's pose before and after, every
collision and outside-room item with `new: true` for those the layout does not have now, and `resolved_collisions`.
Items locked in the scene are refused unless `allow_locked=True`; objects locked in Rhino always are.

**The commit** reads the document again and refuses, with nothing changed, when

- another document is open (also after Save As: propose again);
- an edited item has another pose, shape, room, lock or object than at the proposal (`changed_items`);
- the check gives other collisions or outside-room items than in the proposal. Other items may have moved as long as
  that stays the same; the ledger takes their new places too;
- there are new collisions and `allow_new_collisions` is not set. New outside-room items are listed but do not stop it;
- a Rhino command is running, or undo recording is off: a failure could not be taken back then.

The script checks the document, undo and the place of each object it moves or deletes once more before its first change.
After that any failure throws, and the bridge undoes the script's undo record (`ScriptExecutor.CloseUndoRecord`).
The bridge does not report whether that undo worked, so the document is read again and compared with the reading before:
`document_changed` is `false`, `true` (look at it in Rhino) or `null` (Rhino could not be read). The script's
own report file decides whether all was done, so a lost or late reply is not taken for a failure. Then the
document is read once more and saved to the ledger as one `edit_scene` revision. If only that last step fails, the
reply says so (`ledger_changed: false`) and `sync_scene` catches up.

**Proposals are kept in the local database** for 24 hours. They survive a restart of the server, and `almond-mcp read`
can propose what `almond-mcp edit` commits, which are two processes. That is safe because a commit trusts nothing but
the document it has just read. A proposal can be committed once; after a refusal or a failure that changed nothing it
can be tried again.

Not included:

- Assets without a clean block cannot be placed by an edit. `place_generated_asset` imports a file with a Rhino command,
  and whether that import joins the script's undo record has not been shown. Place it with that tool and a `scene_id`
  first; from then on edits can move it.
- There is no preview drawn in Rhino. It would need a display conduit in almondbridge, as nothing may be baked.
- Edits need almondbridge 0.9, and a scene whose ledger has no edits waiting for the document (`sync_scene` first).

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

`scene_edit.preview(state, document, scene_edit.read_edits(edits), store.get_asset, check)` gives the same plan for a
layout after edits, with `check = lambda plan: store.validate_scene(scene_id, limit=None, plan=plan)`.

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
9. With the second document open, sync the first scene: refused, nothing written. The same with an item of the first
   scene pasted into a new, empty document; there `sync_scene()` without an id starts a new scene with that item.
10. Repeat 1 to 3 in a document in metres and one in feet.
11. Place a block with SubD parts (a sofa): `validate_scene_layout` reports no
    `differs_from_library`.
12. With the 0.8 almondbridge: moves, copies and deletions are followed, and the reply
    says rooms cannot be read.

Scene edits. The tests cannot show any of this, because their Rhino is a stand-in:

13. One proposal that moves and turns a block and a loose mesh, deletes an item, locks one and places two blocks
    of which one is new to the document (a sofa: SubD parts). Nothing changes in Rhino at the proposal, and the document is
    not marked as modified. After the commit the poses in the reply match Rhino's.
14. One `Undo` takes all of it back: places, deletion, tags and both blocks. Note whether the entries in `DocumentText`
    went back too, then `sync_scene`. `Redo`, then `sync_scene` again.
15. Failure: after a proposal that moves two items, put the second on its own layer and lock that layer (or make the failure
    otherwise certain), then commit. If Rhino refuses, the first item is back, `document_changed` is false, `DocumentText`
    and the block list are as before, `Undo` undoes your own last action and `Redo` offers nothing. If Rhino moves
    objects on locked layers after all, note that.
16. Move an item by hand between proposal and commit: refused. Start `Move` and leave it waiting for a point, then commit:
    "A Rhino command is running", and the command goes on undisturbed.
17. Move a hidden item, and a mirrored and an unevenly scaled copy: their shape stays.
18. Repeat 13 and 14 in a document in metres and one in feet.
