"""The places that must agree when the wind study grows: a result, a solver or a setting added in one of them only
would otherwise show up as an error in Rhino."""
from __future__ import annotations

import inspect
import re
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("numba")
from almond_mcp.environment import studies  # noqa: E402
from almond_mcp.environment.wind import backend_cl, backend_numba, backends, frames, metrics, study, tools  # noqa: E402
from tests.test_wind import _StubMCP, box  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_every_result_is_offered_everywhere():
    names = list(metrics.METRICS)
    tool = tools.register(_StubMCP(), send=None)["analyze_wind"]
    literal = re.search(r"display: Annotated\[Literal\[(.*?)\]", inspect.getsource(tools)).group(1)
    plugin = re.search(r"Displays = \{(.*?)\}", _read("RhinoAlmondBridge/WindPanel.cs")).group(1)
    page = re.search(r'<select id="wd-display">(.*?)</select>', _read("almond_mcp/library_ui/index.html")).group(1)
    assert re.findall(r'"(\w+)"', literal) == names and "display" in inspect.signature(tool).parameters
    assert re.findall(r'"(\w+)"', plugin) == names
    assert re.findall(r'value="(\w+)"', page) == names
    for name, m in metrics.METRICS.items():
        assert m.array == f"wind_{name}"                    # how the plug-in builds it (WindPanel.Metric)
        assert m.array in studies.DISPLAY and m.title and m.unit and m.explained(1.5, 4.0)


def test_a_new_result_reaches_the_live_view_the_run_and_the_pictures(tmp_path, monkeypatch):
    """Added to the two tables only, as the guide says."""
    monkeypatch.setenv(studies.RUNS_ENV, str(tmp_path / "runs"))
    monkeypatch.setitem(studies.DISPLAY, "wind_force", ("Pa", 0, None, "wind", "Wind pressure"))
    monkeypatch.setitem(metrics.METRICS, "force", metrics.Metric(
        "wind_force", lambda plane, ref: 0.6 * np.asarray(plane["speed"]) ** 2, lambda ref: 20.0, lambda h, ref: "0.6 v2"))
    monkeypatch.setattr(metrics, "ARRAYS", [m.array for m in metrics.METRICS.values()])
    from almond_mcp.environment.wind.domain import Wind
    res = study.run_study([box(-8, -8, 8, 8, 24)], Wind(5.0, 270.0, reference="site"), backend="numba", dx=5.0,
                          display="force", frames_dir=str(tmp_path / "live"), max_flow_throughs=1.5)
    _, arrays = studies.load_run(res["run_id"])
    assert np.allclose(arrays["wind_force"], 0.6 * arrays["wind_speed"] ** 2, rtol=1e-4)
    status = (tmp_path / "live" / "status.json").read_text(encoding="utf-8")
    assert '"unit": "Pa"' in status and "Wind pressure" in status and res["vmax"] == 20.0 and res["unit"] == "Pa"
    assert any(Path(p).name == "wind_force.png" for p in res["images"])
    with pytest.raises(ValueError, match="display must be"):
        study.run_study([box(-8, -8, 8, 8, 24)], Wind(5.0, 270.0), backend="numba", display="nope")


@pytest.mark.parametrize("solver", [backend_cl.OpenCLBackend, backend_numba.NumbaBackend])
def test_solvers_have_every_method_the_study_calls(solver):
    wanted = {n: f for n, f in vars(backends.Backend).items() if not n.startswith("_") and callable(f)}
    assert {"step", "sample", "accumulate", "close"} <= set(wanted)
    for name, method in wanted.items():
        assert list(inspect.signature(getattr(solver, name)).parameters) == list(inspect.signature(method).parameters), name
    assert solver.kind and isinstance(inspect.getattr_static(solver, "label"), property)


def test_the_panel_and_the_tool_reach_the_same_settings():
    """A setting of run_study that neither passes on is one nobody can use."""
    from almond_mcp.environment.wind import engine
    passed = set(re.findall(r"(\w+)=", inspect.getsource(engine.run))) | set(re.findall(r"(\w+)=", inspect.getsource(tools)))
    settings = set(inspect.signature(study.run_study).parameters) - {"bodies", "wind", "run_id", "max_seconds"}
    assert settings <= passed, settings - passed


def test_frame_files_keep_their_format():
    """WindView.cs, and plug-ins already installed, read these files by these marks."""
    view = _read("RhinoAlmondBridge/WindView.cs")
    for magic in (frames.GRID_MAGIC, frames.FRAME_MAGIC):
        assert all(f"b[{i}] != '{chr(c)}'" in view for i, c in enumerate(magic))
