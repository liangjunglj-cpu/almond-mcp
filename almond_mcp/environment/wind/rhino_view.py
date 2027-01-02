"""Showing a wind frames folder in Rhino.

Plug-ins with the ``wind_view`` bridge request draw it with RhinoAlmondBridge.WindView. Older plug-ins get
the very same conduit source compiled through ``execute`` (Roslyn, in Rhino's process): it then lives
until Rhino closes or the view is cleared, and is found again through an AppDomain slot.
"""
from __future__ import annotations

import json
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Callable


Sender = Callable[[bytes, float], str]
_SLOT = "AlmondWindView.stop"
KEEP_RUNS = 8
ABANDONED_S = 24 * 3600         # WindPanel.NewLiveFolder follows the same two rules


def live_root() -> Path:
    """Where live frames go: the user's temp folder, NOT Almond's data folder. An MCP server started by a
    packaged (MSIX) app such as Claude Desktop writes to %LOCALAPPDATA% through a private copy that Rhino
    cannot see; the temp folder is shared. Keeps the 8 newest run folders, and every one whose study may still
    be writing to it."""
    d = Path(tempfile.gettempdir()) / "almond-wind" / "live"
    d.mkdir(parents=True, exist_ok=True)
    try:
        runs = sorted((p for p in d.iterdir() if p.is_dir() and p.name.startswith("run-")),
                      key=lambda p: p.stat().st_mtime, reverse=True)
        for old in runs[KEEP_RUNS:]:
            if _finished(old):
                shutil.rmtree(old, ignore_errors=True)
    except OSError:
        pass
    return d


def _finished(folder: Path) -> bool:
    """The study said so in status.json, or the folder has not changed for a day (it ended without saying so)."""
    try:
        if json.loads((folder / "status.json").read_text(encoding="utf-8")).get("done") is True:
            return True
    except (OSError, ValueError, AttributeError):
        pass
    try:
        return time.time() - folder.stat().st_mtime > ABANDONED_S
    except OSError:
        return False


def conduit_source() -> str:
    here = Path(__file__).resolve()
    for cand in (here.parents[2] / "data" / "wind" / "WindView.cs",              # installed wheel
                 here.parents[3] / "RhinoAlmondBridge" / "WindView.cs"):         # checkout
        if cand.is_file():
            return cand.read_text(encoding="utf-8")
    raise FileNotFoundError("WindView.cs is missing from this installation")


def _literal(path: str) -> str:
    p = str(path)
    if '"' in p or "\n" in p:
        raise ValueError("Folder paths cannot contain quotes or newlines")
    return p


def prototype_script(folder: str | None, version: str = "p") -> str:
    """C# for the bridge's execute: (re)start the wind view on ``folder``; None clears it."""
    src = conduit_source()
    ns = "AlmondWindProto_" + re.sub(r"[^A-Za-z0-9]", "", version)
    src = src.replace("namespace RhinoAlmondBridge", f"namespace {ns}")
    if folder is None:
        start = ""
    else:
        start = (f'var v = new {ns}.WindView(@"{_literal(folder)}"); v.Start();\n'
                 f'    AppDomain.CurrentDomain.SetData("{_SLOT}", (Action)v.Stop);')
    return src + f'''

public class Script {{
  public static System.Collections.Generic.List<Guid> Run(RhinoDoc doc) {{
    var old = AppDomain.CurrentDomain.GetData("{_SLOT}") as Action;
    if (old != null) {{ old(); AppDomain.CurrentDomain.SetData("{_SLOT}", null); }}
    {start}
    doc.Views.Redraw();
    return new System.Collections.Generic.List<Guid>();
  }}
}}
'''


def doc_info(send: Sender, folder: Path) -> dict:
    """{"units_to_m", "rhino_north_deg"} of the open document, written by a small script into ``folder``
    (execute replies carry no values). Used when the geometry did not come from Rhino (blocks=...)."""
    out = Path(folder) / "doc.json"
    code = f"""
public class Script {{
  public static System.Collections.Generic.List<Guid> Run(RhinoDoc doc) {{
    double north = 0.0;
    try {{ north = doc.Lights.Sun.North; }} catch {{ }}
    var C = System.Globalization.CultureInfo.InvariantCulture;
    System.IO.File.WriteAllText(@"{_literal(str(out))}", "{{\\"units_to_m\\":" +
      RhinoMath.UnitScale(doc.ModelUnitSystem, UnitSystem.Meters).ToString("R", C) +
      ",\\"rhino_north_deg\\":" + north.ToString("R", C) + "}}");
    return new System.Collections.Generic.List<Guid>();
  }}
}}
"""
    r = _call(send, {"type": "execute", "script": code}, 60.0)
    if r.get("status") != "success":
        raise RuntimeError(f"Rhino could not report its units: {r.get('message')}")
    return json.loads(out.read_text(encoding="utf-8"))


def _call(send: Sender, payload: dict, timeout: float = 60.0) -> dict:
    reply = json.loads(send(json.dumps(payload).encode("utf-8"), timeout))
    return reply if isinstance(reply, dict) else {"status": "error", "message": str(reply)}


def show(send: Sender, folder: str | None) -> dict:
    """Show (folder) or clear (None) the live wind view. Returns {"status", "via": "plugin" | "execute"}."""
    action = "clear" if folder is None else "show"
    reply = _call(send, {"type": "wind_view", "action": action, "dir": str(folder or "")})
    if reply.get("status") == "success":
        if folder is None:          # a prototype view from an older session may also be running
            _call(send, {"type": "execute", "script": prototype_script(None)}, 120.0)
        return {"status": "success", "via": "plugin"}
    msg = str(reply.get("message") or reply.get("error") or "")
    if "unknown request type" not in msg.lower():
        return {"status": "error", "message": msg or "Rhino refused the wind view"}
    # an almondbridge without wind_view: compile the same conduit through execute
    import hashlib
    ver = hashlib.sha1(conduit_source().encode("utf-8")).hexdigest()[:10]
    r2 = _call(send, {"type": "execute", "script": prototype_script(folder, ver)}, 120.0)
    if r2.get("status") != "success":
        return {"status": "error", "message": f"Rhino could not start the wind view: {str(r2.get('message'))[:500]}"}
    return {"status": "success", "via": "execute"}
