"""assign_material reports the structural tags only when it wrote them."""
import json

import pytest

from almond_mcp import server


@pytest.mark.parametrize("written", [True, False])
def test_structural_tags_are_reported_only_when_written(monkeypatch, written):
    scripts = []

    def send(payload, timeout=60.0):
        scripts.append(json.loads(payload)["script"])
        return json.dumps({"status": "success", "guids": ["00000000-0000-0000-0000-000000000001"]})

    monkeypatch.setattr(server, "_send_and_receive", send)
    material = sorted(server.material_library.materials)[0]
    reply = json.loads(server.assign_material(guids=["00000000-0000-0000-0000-000000000001"], material_id=material,
                                              attach_metadata=written, structural_role="joist"))
    assert reply["status"] == "success"
    assert ("almond:structural_role" in scripts[0]) is written
    assert (reply.get("structural_role") == "joist") is written
    assert any("not written" in w for w in reply.get("warnings", [])) is not written
