"""Loads stored on the drawn members (almond:load) must give the solver what the benchmark model had."""
import copy
import json

import numpy as np
import pytest

from almond_mcp import drawn_loads as dl
from almond_mcp import native_structure, server, structure_study
from almond_mcp import structural_references as sr

REFERENCES = ["arch", "canopy", "l-bracket", "mixed-supports", "moment-frame", "portal", "warehouse", "space-grid",
              "braced-tower", "diagrid", "pratt-truss", "vierendeel"]


def exported(model: dict, split: int | None = None, backwards: bool = False) -> tuple[dict, dict]:
    """What the bridge exports for a drawn model, and each curve's text: no loads, a source GUID per member."""
    texts, members = {}, []
    for i, (member, text) in enumerate(zip(model["members"], dl.member_text(model))):
        guid = f"00000000-0000-0000-0000-{i:012d}"
        texts[guid] = text
        a, b = member["points"][0], member["points"][-1]
        middle = (np.add(a, b) / 2).tolist()
        for points in ([[a, middle], [middle, b]] if i == split else [member["points"]]):
            members.append({**member, "points": points[::-1] if backwards else points, "source_guids": [guid],
                            "curve_start_m": a, "curve_end_m": b})
    out = {k: v for k, v in copy.deepcopy(model).items() if k != "loads"}
    return {**out, "members": members}, texts


def total(loads: list[dict], model: dict) -> np.ndarray:
    """Resulting force per case, kN."""
    out = np.zeros((2, 3))
    for load in loads:
        case = "GQ".index(load["case"])
        if "point_m" in load:
            out[case] += load["force_kn"]
        else:
            a, b = (np.asarray(model["members"][load["member"]]["points"][i]) for i in (0, -1))
            mean = np.add(load["w_start_kn_m"], load.get("w_end_kn_m", load["w_start_kn_m"])) / 2
            out[case] += mean * np.linalg.norm(b - a)
    return out


@pytest.mark.parametrize("reference_id", REFERENCES)
def test_every_reference_keeps_its_loads(reference_id):
    _, _, model, _ = sr.reference_model(server.structural_index, reference_id, None, lateral_restraints=True)
    drawn, texts = exported(model)
    loads = dl.to_model(drawn, texts)
    assert len(loads) == len(model["loads"]) > 0
    assert total(loads, drawn) == pytest.approx(total(model["loads"], model), rel=1e-5, abs=1e-6)


@pytest.mark.parametrize("reference_id", ["portal", "canopy", "pratt-truss"])
def test_the_drawn_reference_gets_the_benchmarks_verdict(reference_id):
    entry, _, model, _ = sr.reference_model(server.structural_index, reference_id, None, lateral_restraints=True)
    study = sr.study_settings(entry)
    settings = dict(fixed_supports=study["fixed_supports"], self_weight=study["self_weight"],
                    connections=study["connections"], stability=study["stability"])
    drawn, texts = exported(model)
    drawn["loads"] = dl.to_model(drawn, texts)
    want, got = (native_structure.validate(m, entry["structure_type"], 0.0, study["material"], **settings)
                 for m in (model, drawn))
    assert got["status"] == want["status"]
    for key in ("utilization_ratio", "max_displacement_mm"):
        assert got["results"][key] == pytest.approx(want["results"][key], rel=1e-4)


@pytest.mark.parametrize("backwards", [False, True])
def test_a_split_or_reversed_curve_keeps_a_varying_load(backwards):
    model = {"members": [{"points": [[0, 0, 0], [8, 0, 0]]}],
             "loads": [{"member": 0, "w_start_kn_m": [0, 0, -2], "w_end_kn_m": [0, 0, -10], "case": "G"},
                       {"point_m": [8, 0, 0], "force_kn": [0, 0, -5], "moment_knm": [0, 3, 0], "case": "Q"}]}
    assert dl.member_text(model) == ["G 0.0 0.0 -2.0 / 0.0 0.0 -10.0; Q end 0.0 0.0 -5.0 0.0 3.0 0.0"]
    drawn, texts = exported(model, split=0, backwards=backwards)
    *lines, point = sorted(dl.to_model(drawn, texts), key=lambda load: "point_m" in load)
    assert point == {"point_m": [8, 0, 0], "force_kn": [0, 0, -5], "moment_knm": [0, 3, 0], "case": "Q"}
    ends = [[line["w_start_kn_m"][2], line["w_end_kn_m"][2]] for line in lines]
    assert ends == ([[-6, -2], [-10, -6]] if backwards else [[-2, -6], [-6, -10]])


@pytest.mark.parametrize("text", ["5", "Q", "Q 1 2", "W 0 0 -1", "Q 0 0 nan", "Q start 1 2 3 4", "Q 1 2 3 / 4", "Q a b c"])
def test_text_that_is_not_a_load_is_refused_with_an_example(text):
    with pytest.raises(ValueError, match="Write for example"):
        dl.parse(text)


def test_attach_asks_an_older_bridge_for_the_text():
    model = {"members": [{"points": [[0, 0, 0], [4, 0, 0]], "source_guids": ["AB"], "name": "M1"}]}
    asked = []

    def send(payload, timeout):
        asked.append(json.loads(payload))
        return json.dumps({"status": "ok", "objects": [{"id": "ab", "metadata": {"almond:load": "Q 0 0 -3"}}]})

    report = dl.attach(model, send)
    assert report == {"members": 1, "total_kn": {"G": 0.0, "Q": 12.0}} and "12.0 kN variable" in dl.note(report)
    assert asked == [{"type": "scene_inventory", "guids": ["ab"]}]
    assert model["loads"][0]["w_start_kn_m"] == [0, 0, -3]
    bare = {"members": model["members"]}
    assert dl.attach(bare, lambda *a, **k: json.dumps({"status": "ok", "objects": []})) is None and "loads" not in bare


def test_loads_that_cannot_be_read_are_a_warning_on_the_result():
    model = {"members": [{"points": [[0, 0, 0], [4, 0, 0]], "source_guids": ["AB"]}], "warnings": ["first"]}
    assert dl.attach(model, lambda *a, **k: json.dumps({"status": "error"})) is None
    assert model["warnings"][0] == "first" and "verdict is not valid" in model["warnings"][1]


def test_the_exported_text_is_used_without_asking():
    model = {"members": [{"points": [[0, 0, 0], [4, 0, 0]], "source_guids": ["AB"], "load": "G 0 0 -3; Q end 0 0 -5"},
                         {"points": [[4, 0, 0], [8, 0, 0]], "source_guids": ["CD"], "load": None}]}

    def send(*_, **__):
        raise AssertionError("the export already has the loads")

    assert dl.attach(model, send) == {"members": 1, "total_kn": {"G": 12.0, "Q": 5.0}}
    assert len(model["loads"]) == 2


@pytest.mark.parametrize("reference_id", ["diagrid", "portal", "canopy"])
def test_the_panels_run_gets_the_benchmarks_verdict(reference_id):
    """The Rhino panel sends its export to structure_study, not to the MCP tools."""
    entry, _, model, _ = sr.reference_model(server.structural_index, reference_id, None, lateral_restraints=True)
    study = sr.study_settings(entry)
    kind = "truss" if entry["structure_type"] == "truss" else "frame"
    want = native_structure.validate(model, kind, 0.0, study["material"], fixed_supports=study["fixed_supports"],
                                     self_weight=study["self_weight"], connections=study["connections"],
                                     stability=study["stability"])
    drawn, texts = exported(model)
    for member in drawn["members"]:
        member["load"] = texts[member["source_guids"][0]] or None
    out = structure_study.run({"model": {"status": "ok", **drawn}, "settings": {
        "structure": kind, "material": study["material"], "load_kn": 0.0, "fixed_rotations": study["fixed_supports"],
        "self_weight": study["self_weight"], "connections": study["connections"], "stability": study["stability"]}})
    assert out["status"] == want["status"], out.get("message")
    assert out["validation"]["results"]["utilization_ratio"] == pytest.approx(want["results"]["utilization_ratio"], rel=1e-4)
    assert out["validation"]["drawn_loads"]["members"] > 0
    assert "drawn on members" in out["draw"]["load_label"] and "drawn_loads" not in out["draw"]["result"]
    if reference_id == "diagrid":
        assert out["status"] == "fail" and out["validation"]["results"]["utilization_ratio"] > 1.1
