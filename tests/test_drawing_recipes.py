"""Drawing recipes: the files are sound, and applying one reaches Rhino as layers, then linetypes and hatches."""
import json
import re
from pathlib import Path

import pytest

from almond_mcp import drawing_style, server

ROOT = Path(__file__).resolve().parents[1] / "DrawingRecipes"
RECIPES = {json.loads(p.read_text(encoding="utf-8"))["recipe_id"]: p for p in ROOT.glob("*.json")}


def load(recipe_id):
    return {**json.loads(RECIPES[recipe_id].read_text(encoding="utf-8")), "_source_file": str(RECIPES[recipe_id])}


@pytest.mark.parametrize("recipe_id", sorted(RECIPES))
def test_recipe_is_sound(recipe_id):
    recipe = load(recipe_id)
    paths = [layer["path"] for layer in recipe["layers"]]
    assert len(paths) == len(set(paths)) and all(p.startswith("ALMOND-DRAW::") for p in paths)
    for layer in recipe["layers"]:
        assert 0.05 <= layer["plot_weight_mm"] <= 0.7
        assert all(0 <= c <= 255 for c in (*layer["color"], *layer["plot_color"]))
        # the bridge can make the last two itself
        assert layer["linetype"] in {"Continuous", "ALMOND Hidden", "ALMOND DashDot", *recipe.get("linetypes", {})}
    for dashes in recipe.get("linetypes", {}).values():
        assert len(dashes) % 2 == 0 and all(mm > 0 for mm in dashes)


def test_light_section_stays_light():
    recipe = load("light_section_v1")
    pens = {layer["path"].split("::")[1]: (layer["plot_weight_mm"], layer["plot_color"][0]) for layer in recipe["layers"]}
    assert {n for n, (w, _) in pens.items() if w >= 0.35 and n != "SKY"} == {"GROUND-LINE", "SECTION-CUT", "CUT-SOLID"}
    for fine in ("", "-FINE"):  # further away is never heavier or darker
        near, middle, far = (pens[f"SEEN-{band}{fine}"] for band in ("NEAR", "MIDDLE", "FAR"))
        assert near[0] > middle[0] >= far[0] and near[1] <= middle[1] < far[1]
    assert pens["CONTEXT"][0] < pens["SEEN-FAR"][0] and pens["CONTEXT"][1] > pens["SEEN-FAR"][1]
    # switching from the heavier recipe must leave none of its pens behind
    axon = {layer["path"].split("::")[1]: layer["plot_weight_mm"] for layer in load("technical_axon_v1")["layers"]}
    assert set(axon) <= set(pens)
    assert all(pens[n][0] <= w for n, w in axon.items() if n != "ENTOURAGE")


def test_light_section_hatches_match_the_pat_file():
    recipe = load("light_section_v1")
    names = re.findall(r"^\*([^,\n]+)", drawing_style.hatch_path(recipe).read_text(encoding="utf-8"), re.M)
    assert sorted(names) == sorted(recipe["hatches"])


@pytest.mark.parametrize("name", ["../x.pat", "C:/x.pat", "x.txt", "missing.pat"])
def test_hatch_file_must_sit_beside_the_recipe(name):
    with pytest.raises(ValueError):
        drawing_style.hatch_path({"hatch_file": name, "_source_file": str(ROOT / "a.json")})


def test_no_script_when_a_recipe_needs_none():
    assert drawing_style.extras_script({"layers": []}, "r.txt") is None


def bridge(sent, report):
    def send(payload, timeout=60.0):
        request = json.loads(payload)
        sent.append(request)
        if request["type"] == "execute":
            target = re.search(r'WriteAllText\(@"([^"]+)"', request["script"]).group(1)
            if report:
                Path(target).write_text(report, encoding="utf-8")
            return json.dumps({"status": "success" if report else "compile_error", "message": "no"})
        return json.dumps({"status": "success", "layers": [
            {"path": layer["path"], "linetype": "Continuous"} for layer in request["layers"]]})
    return send


def test_apply_sends_layers_then_linetypes_and_hatches(monkeypatch):
    sent = []
    monkeypatch.setattr(server, "_send_and_receive", bridge(sent, "ok|5"))
    reply = json.loads(server.apply_drawing_style("light_section_v1"))
    assert [r["type"] for r in sent] == ["apply_drawing_style", "execute"]
    assert {layer["linetype"] for layer in sent[0]["layers"]} == {"Continuous"}  # or the bridge invents the dashes
    assert "ALMOND Strata|ALMOND-DRAW::STRATA|6,2,0.5,2" in sent[1]["script"]
    assert "light_section.pat" in sent[1]["script"] and "@@" not in sent[1]["script"]
    assert reply["hatch_patterns"] == 5 and "warning" not in reply
    assert {x["path"]: x["linetype"] for x in reply["layers"]}["ALMOND-DRAW::STRATA"] == "ALMOND Strata"


@pytest.mark.parametrize("report", ["error|No layer X", ""])
def test_apply_keeps_the_layers_when_the_rest_fails(monkeypatch, report):
    monkeypatch.setattr(server, "_send_and_receive", bridge([], report))
    reply = json.loads(server.apply_drawing_style("light_section_v1"))
    assert reply["status"] == "success" and "linetypes and hatches are not" in reply["warning"]


def test_apply_stops_when_the_layers_fail(monkeypatch):
    sent = []
    def send(payload, timeout=60.0):
        sent.append(payload)
        return json.dumps({"status": "error", "message": "No active Rhino document."})
    monkeypatch.setattr(server, "_send_and_receive", send)
    assert json.loads(server.apply_drawing_style("light_section_v1"))["status"] == "error" and len(sent) == 1


def test_the_drawing_skill_carries_the_same_recipe():
    skill = ROOT.parent / "skills" / "light-section-drawing" / "assets"
    if not skill.is_dir():
        pytest.skip("skills are not part of this distribution")
    for name in ("light_section.json", "light_section.pat"):
        assert (skill / name).read_text(encoding="utf-8") == (ROOT / name).read_text(encoding="utf-8")
