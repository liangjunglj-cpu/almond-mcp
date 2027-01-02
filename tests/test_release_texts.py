"""The texts that ship with a release name the right version and the right number of models."""
import json
import re
from pathlib import Path

import pytest

from almond_mcp import __version__

ROOT = Path(__file__).resolve().parents[1]
MODELS = len(json.loads((ROOT / "GeneratedAssetfiles/manifest.json").read_text(encoding="utf-8"))["assets"])
MANIFEST, QUICKSTART = "RhinoAlmondBridge/yak/manifest.yml", "docs/rhino-archive-quickstart.md"


def text(path):
    return re.sub(r"\s+", " ", (ROOT / path).read_text(encoding="utf-8"))


@pytest.mark.parametrize("path, phrase", [
    (MANIFEST, r"Includes (\d+) generated GLB models"),
    (QUICKSTART, r"rotate (\d+) generated models"),
    (QUICKSTART, r"the (\d+) included generated GLBs"),
    ("README.md", r"All (\d+) generated models now carry"),
    ("docs/food4rhino-listing.md", r"library of (\d+) generated 3D models"),
    ("docs/food4rhino-listing.md", r"\*\*Models\.\*\* (\d+) generated 3D models"),
])
def test_model_count(path, phrase):
    assert re.findall(phrase, text(path)) == [str(MODELS)]


@pytest.mark.parametrize("path", [MANIFEST, QUICKSTART])
def test_install_instructions_name_this_version(path):
    named = re.findall(r"almond(?:-mcp|bridge)(?:==|@|-| )(\d+\.\d+\.\d+)", text(path))
    assert named and set(named) == {__version__}


def test_readme_describes_this_version():
    whats_new = (ROOT / "README.md").read_text(encoding="utf-8").split("## What's new", 1)[1]
    assert re.search(r"^### (.+)$", whats_new, re.M).group(1).strip() == __version__
