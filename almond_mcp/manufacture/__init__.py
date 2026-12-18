"""Manufacture: from the Rhino model to something a machine makes (docs/manufacture.md).

* ``laser_cut``: solids -> flat, labelled, nested cut sheets (prepare_laser_cut, AlmondLaserCut).
* ``print_3d``: solids and meshes -> a sliced preview with supports, time and filament, and the
  STL / 3MF files to print from (prepare_3d_print, AlmondPrint3D).

Both run the same way: Rhino exports the geometry, the preparation is plain numpy and shapely with
no Rhino, and Rhino adds the result. ``run`` in each module is that job against anything that can
run a script in Rhino; ``serve`` here is the conversation with the Rhino commands.
"""
from __future__ import annotations

import json

from almond_mcp import __version__


def serve(run, keys: tuple, protocol: int, what: str, stdin, stdout) -> int:
    """The engine side of a manufacture command in Rhino (``almond-mcp laser``, ``almond-mcp print``).

    The command starts the process and they talk in JSON lines. One request line comes in on
    stdin (the arguments of ``run`` named in ``keys``, or {"ping": true}). Each
    {"step": "run", "what", "script"} line going out asks the command to run that C# script in
    Rhino and to answer with one line, {"status": "success"} or {"status": "error", "message"}.
    {"step": "done", ...} is the reply and ends the conversation. Every line going out carries
    "protocol".
    """
    def say(message: dict) -> None:
        stdout.write(json.dumps({"protocol": protocol, **message}, allow_nan=False) + "\n")
        stdout.flush()

    def execute(script: str, label: str) -> dict:
        say({"step": "run", "what": label, "script": script})
        line = stdin.readline()
        if not line.strip():
            raise RuntimeError("Rhino stopped answering.")
        answer = json.loads(line.lstrip("\ufeff"))
        return answer if isinstance(answer, dict) else {"status": "error", "message": "Rhino sent no result."}

    try:
        request = json.loads(stdin.readline().lstrip("\ufeff") or "{}")
        if not isinstance(request, dict):
            raise ValueError("The request must be a JSON object.")
    except ValueError as exc:
        say({"step": "done", "status": "error", "version": __version__, "message": f"Bad request: {exc}"})
        return 1
    if request.get("ping"):
        say({"step": "done", "status": "ok", "version": __version__})
        return 0
    try:
        reply = run(execute, **{key: request[key] for key in keys if key in request})
    except Exception as exc:   # the command is waiting for a line: it always gets one
        reply = {"status": "error", "message": f"{what} failed: {exc}"}
    say({"step": "done", "version": __version__, **reply})
    return 0 if reply["status"] == "success" else 1
