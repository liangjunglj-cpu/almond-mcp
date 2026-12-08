"""Send a C# script file to the Almond Rhino bridge, with KEY=VALUE placeholder substitution.

    python run_cs.py make2d_stats.cs VAR=BASELINE YBAND=-3000

__OUT__ in a script becomes this folder's results/ directory (JSON, 3dm and PNG outputs).
The bridge runs C# on Rhino's UI thread; timeout_s lifts its default 60 s limit.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..")))
from almond_mcp import bridge_client  # noqa: E402

path, *subs = sys.argv[1:]
src = open(path, encoding="utf-8").read()
out = os.path.join(HERE, "results") + os.sep
os.makedirs(out + "img", exist_ok=True)
src = src.replace("__OUT__", out)
for s in subs:
    k, v = s.split("=", 1)
    src = src.replace(f"__{k}__", v)
reply = bridge_client.send(json.dumps({"type": "execute", "script": src, "timeout_s": 580}).encode("utf-8"), timeout=600)
r = json.loads(reply)
print(r.get("status"), r.get("message", "")[:2000])
