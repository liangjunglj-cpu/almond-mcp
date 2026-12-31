"""Loads that a member carries in the drawing, as ``almond:load`` user text on its curve.

Entries are separated by semicolons; the case is G (permanent) or Q (variable):

- ``Q 0 0 -12``            line load in world directions, kN/m, along the whole curve
- ``G 0 0 -5 / 0 0 -8``    varying evenly from the curve's start to its end
- ``Q start 0 0 -15``      point load at the curve's start (or ``end``), kN; three more numbers add a moment, kNm

place_structural_reference writes them, so the structure in Rhino has the loads of its benchmark. Without them all
imposed load was spread evenly over the joints, and a diagrid that fails its benchmark at 113 % passed at 7 %.
"""
from __future__ import annotations

import json
import math
from typing import Callable

import numpy as np

KEY = "almond:load"
CASES = ("G", "Q")
BATCH = 500                     # objects per scene_inventory request


def _numbers(values) -> str:
    return " ".join(repr(round(float(v), 6) + 0.0) for v in values)


def member_text(model: dict) -> list[str]:
    """One text per model member for ``model['loads']``. A nodal load goes on a member that ends there."""
    members = model["members"]
    ends = np.array([[m["points"][0], m["points"][-1]] for m in members], dtype=float).reshape(-1, 3)
    text: list[list[str]] = [[] for _ in members]
    for load in model.get("loads") or []:
        case = str(load.get("case") or "Q")
        if load.get("member") is not None:
            start = load.get("w_start_kn_m", load.get("w_kn_m"))
            end = load.get("w_end_kn_m", start)
            entry = f"{case} {_numbers(start)}" + ("" if np.allclose(start, end) else f" / {_numbers(end)}")
            text[int(load["member"])].append(entry)
            continue
        distance = np.linalg.norm(ends - np.asarray(load["point_m"], dtype=float), axis=1)
        nearest = int(np.argmin(distance))
        if distance[nearest] > 0.001:
            raise ValueError("A point load is not at the end of a member, so it cannot be drawn on one.")
        moment = load.get("moment_knm") or (0, 0, 0)
        values = [*(load.get("force_kn") or (0, 0, 0)), *(moment if any(moment) else ())]
        text[nearest // 2].append(f"{case} {'end' if nearest % 2 else 'start'} {_numbers(values)}")
    return ["; ".join(entries) for entries in text]


def parse(text: str) -> list[dict]:
    """The entries of one ``almond:load`` text. Raises ValueError with the entry that cannot be read."""
    out = []
    for entry in filter(None, (part.strip() for part in text.split(";"))):
        words = entry.split()
        problem = ValueError(f"'{entry}' is not a load. Write for example 'Q 0 0 -12' (kN/m) or 'Q start 0 0 -15' (kN).")
        case = words.pop(0).upper()
        if case not in CASES or not words:
            raise problem
        where = words.pop(0).lower() if words[0].lower() in ("start", "end") else None
        try:
            parts = [[float(v) for v in part.split()] for part in " ".join(words).split("/")]
        except ValueError:
            raise problem from None
        if not all(math.isfinite(v) for part in parts for v in part):
            raise problem
        if where:
            if len(parts) != 1 or len(parts[0]) not in (3, 6):
                raise problem
            out.append({"case": case, "at": where, "force": parts[0][:3], "moment": parts[0][3:] or [0.0, 0.0, 0.0]})
        else:
            if len(parts) > 2 or any(len(part) != 3 for part in parts):
                raise problem
            out.append({"case": case, "start": parts[0], "end": parts[-1]})
    return out


def _source(member: dict) -> str:
    return str((member.get("source_guids") or [""])[0]).lower()


def to_model(model: dict, texts: dict[str, str]) -> list[dict]:
    """``model['loads']`` entries for the exported ``model`` from each curve's text. A curve that was split into
    several members keeps its own start and end: each piece gets the part of a varying load that lies on it."""
    loads, pointed = [], set()
    for index, member in enumerate(model["members"]):
        guid = _source(member)
        if not texts.get(guid):
            continue
        try:
            entries = parse(texts[guid])
        except ValueError as exc:
            raise ValueError(f"The {KEY} text of {member.get('name') or 'a member'} ({guid}): {exc}") from exc
        first, last = (np.asarray(member["points"][i], dtype=float) for i in (0, -1))
        start = np.asarray(member.get("curve_start_m") or first, dtype=float)
        end = np.asarray(member.get("curve_end_m") or last, dtype=float)
        length = float(np.dot(end - start, end - start))
        for n, entry in enumerate(entries):
            if "at" in entry:
                if (guid, n) not in pointed:                    # once per curve, not once per piece
                    pointed.add((guid, n))
                    loads.append({"point_m": (start if entry["at"] == "start" else end).tolist(), "case": entry["case"],
                                  "force_kn": entry["force"], "moment_knm": entry["moment"]})
                continue
            a, b = (np.asarray(entry[k], dtype=float) for k in ("start", "end"))
            share = [float(np.dot(p - start, end - start)) / length if length > 0 else 0.0 for p in (first, last)]
            loads.append({"member": index, "case": entry["case"],
                          **{k: (a + t * (b - a)).tolist() for k, t in zip(("w_start_kn_m", "w_end_kn_m"), share)}})
    return loads


def _total(model: dict, loads: list[dict]) -> dict:
    """Downward force per case, kN."""
    total = dict.fromkeys(CASES, 0.0)
    for load in loads:
        if "point_m" in load:
            total[load["case"]] -= load["force_kn"][2]
            continue
        points = np.asarray(model["members"][load["member"]]["points"], dtype=float)
        length = float(np.linalg.norm(np.diff(points, axis=0), axis=1).sum())
        total[load["case"]] -= (load["w_start_kn_m"][2] + load["w_end_kn_m"][2]) / 2 * length
    return {case: round(value, 3) + 0.0 for case, value in total.items()}


def _from_inventory(guids: list[str], send: Callable[..., str], timeout: float) -> dict[str, str] | None:
    """The texts asked for by object id, for a bridge whose export does not carry them (before 0.9.1)."""
    texts: dict[str, str] = {}
    for i in range(0, len(guids), BATCH):
        try:
            reply = json.loads(send(json.dumps({"type": "scene_inventory", "guids": guids[i:i + BATCH]}).encode("utf-8"),
                                    timeout=timeout))
        except (OSError, ValueError):
            return None
        if not isinstance(reply, dict) or reply.get("status") != "ok":
            return None
        for item in reply.get("objects") or []:
            text = (item.get("metadata") or {}).get(KEY)
            if text and str(text).strip():
                texts[str(item["id"]).lower()] = str(text)
    return texts


def attach(model: dict, send: Callable[..., str] | None = None, timeout: float = 30.0) -> dict | None:
    """Put the loads drawn on the exported members into ``model['loads']``. Returns {"members", "total_kn"} for the
    reply, or None when nothing is drawn. Raises ValueError for text that is not a load.

    almondbridge 0.9.1 exports the text as each member's ``load``; an older one is asked for it through ``send``.
    When that fails the model gets a warning, because a verdict without its loads can be a false pass."""
    members = model["members"]
    if any("load" in m for m in members):
        texts = {_source(m): str(m["load"]) for m in members if str(m.get("load") or "").strip()}
    elif send is None:
        texts = {}
    else:
        texts = _from_inventory(list(dict.fromkeys(filter(None, map(_source, members)))), send, timeout)
        if texts is None:
            model["warnings"] = [*(model.get("warnings") or []),
                                 f"Loads drawn on the members ({KEY} text) could not be read from Rhino. If there are any, "
                                 "they are missing here and the verdict is not valid. Update almondbridge."]
            return None
    if not texts:
        return None
    loads = to_model(model, texts)
    model["loads"] = [*(model.get("loads") or []), *loads]
    return {"members": len(texts), "total_kn": _total(model, loads)}


def note(report: dict) -> str:
    """The sentence for the assumptions of a result."""
    total = report["total_kn"]
    return (f"{report['members']} member(s) carry loads drawn on them ({KEY} text), {total['G']:.1f} kN permanent and "
            f"{total['Q']:.1f} kN variable downwards. They are included; load_kn comes on top of them.")
