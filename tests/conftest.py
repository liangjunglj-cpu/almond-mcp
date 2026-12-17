import os
import sys
import tempfile
from pathlib import Path

# Make the repo checkout importable as the almond_mcp package without an
# editable install (tests run via `uv run pytest` in the project root).
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

# Importing the server opens its state database; by default that is the user's own, with their scenes.
# Set here, before any import, and without setdefault: a path in the environment is a real database too.
os.environ["RHINO_MCP_STATE_DB"] = str(Path(tempfile.mkdtemp(prefix="almond_tests_")) / "state.sqlite3")

# The same for the libraries: a machine set up for another checkout would have its files tested instead of these.
for _name in [n for n in os.environ if n.startswith("RHINO_MCP_") and n.endswith("_DIR")]:
    del os.environ[_name]

from almond_mcp import bridge_client  # noqa: E402

# The suite must never reach a Rhino that happens to be open: placements and room edits write to its
# document. Tests that need a bridge replace server._send_and_receive or run one on another port.
_REAL_BRIDGE_PORT = 5000
_send, _listening = bridge_client.send, bridge_client.listening


def _guarded_send(payload, timeout=60.0, host=None, port=None):
    if (port or bridge_client.PORT) == _REAL_BRIDGE_PORT:
        raise ConnectionRefusedError("The test suite does not talk to the user's Rhino.")
    return _send(payload, timeout=timeout, host=host, port=port)


def _guarded_listening(host=None, port=None, timeout=0.3):
    return (port or bridge_client.PORT) != _REAL_BRIDGE_PORT and _listening(host, port, timeout)


bridge_client.send, bridge_client.listening = _guarded_send, _guarded_listening
