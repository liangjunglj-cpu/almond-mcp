"""Almond's tools on the command line, and the background process behind them."""
import http.client
import json
import os
import subprocess
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from almond_mcp import background, tool_cli

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = {"properties": {
    "query": {"type": "string"}, "limit": {"type": "integer"}, "x_mm": {"type": "number"},
    "locked": {"type": "boolean"}, "guids": {"type": "array", "items": {"type": "string"}},
    "shoebox": {"anyOf": [{"type": "object"}, {"type": "null"}]}, "epw_path": {"type": "string"},
    "output_dir": {"type": "string"}, "bounds": {"anyOf": [{"type": "array", "items": {"type": "number"}}, {"type": "null"}]}, "room": {"$ref": "#/$defs/Room"}}, "$defs": {"Room": {"type": "object"}}}


def build(*pairs, arguments=None, cwd=""):
    return tool_cli.build_arguments(SCHEMA, arguments, list(pairs), cwd)


# ── Arguments and results ───────────────────────────────────────────────────

@pytest.mark.parametrize("name, text, expected", [
    ("query", "42", "42"), ("query", "true", "true"), ("limit", "3", 3), ("x_mm", "-1.5", -1.5),
    ("locked", "yes", True), ("locked", "False", False), ("guids", "a, b", ["a", "b"]),
    ("guids", '["a"]', ["a"]), ("guids", "7f3e", ["7f3e"]), ("guids", "1e5,12", ["1e5", "12"]), ("bounds", "0,0,-2.5", [0, 0, -2.5]), ("shoebox", '{"w": 3}', {"w": 3}),
    ("shoebox", "none", None), ("room", '{"a": 1}', {"a": 1}), ("unknown", "x", "x")])
def test_values_take_the_type_the_tool_expects(name, text, expected):
    assert build((name, text)) == {name: expected}


def test_wrong_values_say_what_is_expected():
    with pytest.raises(ValueError, match="limit='abc' should be integer"):
        build(("limit", "abc"))
    with pytest.raises(ValueError, match="given twice"):
        build(("query", "a"), ("query", "b"))
    with pytest.raises(ValueError, match="--json"):
        build(arguments="text")


def test_pairs_add_to_json_for_one_run_or_many():
    assert build(("limit", "1"), arguments={"query": "a", "limit": 9}) == {"query": "a", "limit": 1}
    assert build(("limit", "1"), arguments=[{"query": "a"}, {"query": "b"}]) == [
        {"query": "a", "limit": 1}, {"query": "b", "limit": 1}]


def test_files_are_found_from_the_callers_folder(tmp_path):
    (tmp_path / "site.epw").write_text("x")
    out = build(("epw_path", "site.epw"), ("output_dir", "new"), ("query", "site.epw"), cwd=str(tmp_path))
    assert out == {"epw_path": str(tmp_path / "site.epw"), "output_dir": str(tmp_path / "new"), "query": "site.epw"}
    assert build(("epw_path", "absent.epw"), cwd=str(tmp_path)) == {"epw_path": "absent.epw"}
    full = str(tmp_path / "site.epw")
    assert build(("epw_path", full), cwd="C:/elsewhere") == {"epw_path": full}


def test_a_value_can_come_from_a_file(tmp_path):
    script = tmp_path / "a.cs"
    script.write_bytes(b"\xef\xbb\xbfvar a = \"b=c\";")
    assert tool_cli.parse_pairs([f"script=@{script}", "a=@@x", "b=1=2"]) == [
        ("script", 'var a = "b=c";'), ("a", "@x"), ("b", "1=2")]
    with pytest.raises(ValueError, match="name=value"):
        tool_cli.parse_pairs(["loose"])


def test_pick_takes_one_part_of_a_result():
    data = {"assets": [{"id": "a"}, {"id": "b"}]}
    assert tool_cli.pick(data, "assets.1.id") == "b" and tool_cli.pick(data, "assets.*.id") == ["a", "b"]
    for bad in ("nope", "assets.5", "assets.0.id.x", "assets.0.id.*"):
        with pytest.raises(ValueError):
            tool_cli.pick(data, bad)


def test_long_results_go_to_a_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(background.RUN_DIR_ENV, str(tmp_path))
    monkeypatch.setattr(tool_cli, "KEPT_RESULTS", 3)
    data = {"status": "success", "rows": ["é" * 50] * 400}
    for _ in range(5):
        tool_cli.show(data, "a/b")
    printed = capsys.readouterr().out
    assert len(printed) < 5 * 2200 and "Top-level parts for --pick: status, rows" in printed
    saved = list((tmp_path / "results").glob("*.json"))
    assert 1 <= len(saved) <= 3 and json.loads(saved[0].read_text(encoding="utf-8")) == data
    tool_cli.show({"a": 1}, "t")
    assert capsys.readouterr().out == '{"a": 1}\n'
    tool_cli.show(data, "t", out=str(tmp_path / "o.json"))
    assert json.loads((tmp_path / "o.json").read_text(encoding="utf-8")) == data


# ── Who may talk to the background Almond ───────────────────────────────────

@pytest.fixture
def listener():
    seen = []

    def answer(message):
        seen.append(message)
        if message.get("op") == "boom":
            raise RuntimeError("boom")
        return {"ok": True}

    port = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), background.make_handler("secret", lambda: port[0], answer))
    port.append(server.server_address[1])
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def post(body=b'{"op": "ping"}', method="POST", **headers):
        connection = http.client.HTTPConnection("127.0.0.1", port[0], timeout=5)
        connection.request(method, "/", body, {"Authorization": "Bearer secret", **headers})
        reply = connection.getresponse()
        return reply.status, reply.read()

    yield post, seen
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("headers", [{"Authorization": "Bearer wrong"}, {"Authorization": ""},
                                     {"Origin": "https://example.com"}, {"Host": "example.com"}])
def test_requests_without_the_token_or_from_a_browser_are_refused(listener, headers):
    post, seen = listener
    assert post(**headers)[0] == 403 and seen == []


def test_only_small_json_objects_are_read(listener):
    post, seen = listener
    assert post(b"[]")[0] == 400 and post(b"not json")[0] == 400
    assert post(**{"Content-Length": str(background.MAX_REQUEST_BYTES + 1)})[0] == 413
    assert post(b"", method="GET")[0] == 501 and seen == []


def test_a_failing_request_does_not_end_the_process(listener):
    post, _ = listener
    status, body = post(b'{"op": "boom"}')
    assert status == 200 and "boom" in json.loads(body)["data"]["message"]
    assert post() == (200, b'{"ok": true}')


# ── End to end ──────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def almond(tmp_path_factory):
    folder = tmp_path_factory.mktemp("almond")
    env = {**os.environ, "PYTHONPATH": str(ROOT), background.RUN_DIR_ENV: str(folder / "run"),
           "RHINO_MCP_STATE_DB": str(folder / "state.sqlite3"), background.IDLE_ENV: "5"}

    def run(*arguments, stdin=b"", **extra):
        return subprocess.run([sys.executable, "-m", "almond_mcp.cli", *arguments], input=stdin, cwd=folder,
                              env={**env, **extra}, capture_output=True, timeout=180)

    run.env, run.folder = env, folder
    yield run
    run("background", "stop")


def test_two_first_commands_at_once_start_one_almond(almond):
    command = [sys.executable, "-m", "almond_mcp.cli", "read", "list_materials", "query=oak", "--pick", "materials.*.name"]
    both = [subprocess.Popen(command, cwd=almond.folder, env=almond.env, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE) for _ in range(2)]
    for process in both:
        out, err = process.communicate(timeout=180)
        assert process.returncode == 0, err
        assert json.loads(out) == ["Oak"]
    status = almond("background").stdout.decode()
    assert "is running (idle" in status


def test_read_edit_find_and_describe(almond):
    assert b"almond-mcp edit" in almond("read", "create_design_scene", "name=x").stdout
    made = almond("edit", "create_design_scene", "name=Ünïcode", "--pick", "scene.name")
    assert made.returncode == 0 and made.stdout.decode("utf-8").strip() == "Ünïcode"
    many = almond("read", "search_generated_assets", "limit=1", "--json", "-", "--pick", "results.*.assets.0.product",
                  stdin=b'\xef\xbb\xbf[{"query": "chair"}, {"query": "sofa"}]')
    assert json.loads(many.stdout) == ["Office chair", "Sofa"]
    assert almond("read", "no_such_tool").returncode == 1
    old = almond("read", "list_generated_assets", "category=bed", "limit=1", "--pick", "library_id")  # merged in 0.9
    assert old.stdout.decode().strip() == "generated_assets" and old.returncode == 0
    assert almond("read", "list_materials", "loose").returncode == 2
    assert b"validate_structure" in almond("tools", "is", "the", "beam", "strong").stdout
    assert b"epw_path" in almond("describe", "climate_summary").stdout
    assert b"execute_rhino_script" in almond("tools").stdout
    assert b"recommend_generated_assets" in almond("guide").stdout


def test_the_token_file_is_removed_when_almond_closes(almond):
    state = almond.folder / "run" / "tools-server.json"
    almond("read", "list_code_packs")
    assert len(json.loads(state.read_text())["token"]) > 30
    if sys.platform != "win32":
        assert state.stat().st_mode & 0o077 == 0
    assert b"Closed" in almond("background", "stop").stdout
    assert not state.exists()
    assert b"No background Almond" in almond("background", "stop").stdout


def test_closing_and_starting_again_repeatedly(almond):
    """Commands read the state file while Almond deletes it, which Windows refuses."""
    state = almond.folder / "run" / "tools-server.json"
    for _ in range(3):
        assert almond("read", "list_code_packs").returncode == 0
        done = threading.Event()

        def keep_reading():
            while not done.is_set():
                try:
                    state.read_text()
                except OSError:
                    pass
        reader = threading.Thread(target=keep_reading, daemon=True)
        reader.start()
        stopped = almond("background", "stop")
        assert b"Closed" in stopped.stdout, stopped.stderr
        done.set()
        reader.join()


def test_changed_settings_restart_it_and_it_closes_when_idle(almond):
    def pid(**extra):
        assert almond("read", "list_code_packs", **extra).returncode == 0
        return json.loads((almond.folder / "run" / "tools-server.json").read_text())["pid"]
    first = pid()
    assert pid() == first
    assert pid(**{background.IDLE_ENV: "0.02"}) != first
    state, deadline = almond.folder / "run" / "tools-server.json", time.monotonic() + 30
    while state.exists() and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not state.exists()
