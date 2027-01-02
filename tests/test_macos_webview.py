"""The Almond panel's page in a real WKWebView, the web view Rhino 8 for Mac gives the panel.

Needs a Mac with Swift, so it runs in its own step of the macos-bridge CI job (ALMOND_WEBVIEW_CHECK=1). It covers
the page, its modules, the tool-path viewer and the /almond-action/ navigations, not Eto or Rhino's panel around them.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
HOST = os.environ.get("ALMOND_ARCHIVE_TEST_HOST")
SESSION = "0123456789abcdef" * 2
pytestmark = [
    pytest.mark.skipif(sys.platform != "darwin", reason="WKWebView is macOS only"),
    pytest.mark.skipif(not (HOST and os.environ.get("ALMOND_WEBVIEW_CHECK")),
                       reason="Set ALMOND_WEBVIEW_CHECK=1 and ALMOND_ARCHIVE_TEST_HOST"),
]


def test_the_panel_page_works_in_wkwebview(tmp_path):
    from build_archive_bundle import build_bundle
    from test_print_3d import job_of, tube
    from almond_mcp.manufacture import timeline

    build_bundle(tmp_path / "archive")
    timeline.write_timeline(job_of(tube(10, 7, 6)), tmp_path / timeline.NAME)
    with subprocess.Popen([HOST, str(tmp_path / "archive")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True) as server:
        try:
            url = server.stdout.readline().strip()
            run = subprocess.run(["swift", str(ROOT / "tests" / "macos" / "wkwebview_check.swift"), url, SESSION,
                                  str(tmp_path / timeline.NAME)], capture_output=True, text=True, timeout=300)
        finally:
            server.stdin.write("\n")
            server.stdin.flush()
    assert run.returncode == 0, run.stderr[-4000:]
    seen = json.loads(run.stdout.strip().splitlines()[-1])
    print(json.dumps(seen, indent=2))
    assert "load_error" not in seen and "timeout" not in seen, seen
    assert not seen.get("errors"), seen["errors"]
    assert seen["receivers"] == "function,function,function,function"
    assert seen["images"] > 0
    # a request to Rhino arrives as a main-frame navigation, data intact, and cancelling it leaves the page alive
    assert seen["action_path"] == f"/almond-action/{SESSION}/manufacture/clear" and seen["action_main_frame"] is True
    assert seen["action_query"] == "data=%7B%22kind%22%3A%22laser%22%7D"
    assert seen["after_action"] == "still here"
    if not seen["webgl2"]:
        pytest.skip("no WebGL2 on this machine, so the tool-path viewer was not checked")
    assert seen["viewer_gl_error"] == 0 and seen["viewer_message"] == "", seen
