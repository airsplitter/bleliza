"""Run with Blender: blender --background --factory-startup --python tests/test_mcp_bridge.py

Starts the Claude bridge, then drives it end to end through the stdio MCP
server (bleliza_utilities/mcp_server.py) in a subprocess. In background mode
Blender's timers do not fire, so this script pumps the job queue itself.
"""
import json
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import bpy

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bleliza_utilities
from bleliza_utilities import mcp_bridge

# ---------------------------------------------------------------- scene
for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj)
for coll in list(bpy.data.collections):
    bpy.data.collections.remove(coll)

scene = bpy.context.scene


def new_collection(name, parent):
    coll = bpy.data.collections.new(name)
    parent.children.link(coll)
    return coll


def grid_mesh(name, coll, cuts):
    me = bpy.data.meshes.new(name)
    verts, faces = [], []
    n = cuts + 1
    for y in range(n + 1):
        for x in range(n + 1):
            verts.append((x, y, 0))
    for y in range(n):
        for x in range(n):
            i = y * (n + 1) + x
            faces.append((i, i + 1, i + n + 2, i + n + 1))
    me.from_pydata(verts, [], faces)
    obj = bpy.data.objects.new(name, me)
    coll.objects.link(obj)
    return obj


group = new_collection("Signs", scene.collection)
lod0 = new_collection("Sign_LOD0", group)
lod1 = new_collection("Sign_LOD1", group)
lod3 = new_collection("Sign_LOD3", group)
tree0 = new_collection("Tree_lod0", group)
tree1 = new_collection("Tree_lod1.001", group)
grid_mesh("SignA_LOD0", lod0, 3)
grid_mesh("SignA_LOD1", lod1, 1)
grid_mesh("SignA_LOD3", lod3, 2)       # more tris than LOD1 -> flagged
grid_mesh("Tree_LOD0", tree0, 2)
grid_mesh("Tree_LOD1", tree1, 1)
mat = bpy.data.materials.new("Roof_mat")
bpy.data.objects["SignA_LOD0"].data.materials.append(mat)

# Tests call register() directly, so add the add-on entry that preferences hang on.
if "bleliza_utilities" not in bpy.context.preferences.addons:
    bpy.context.preferences.addons.new().module = "bleliza_utilities"
bleliza_utilities.register()
prefs = mcp_bridge._prefs()
assert prefs is not None, "add-on preferences not found"

# ---------------------------------------------------------------- server
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
srv = mcp_bridge.start_server(port)

proc = subprocess.Popen(
    [sys.executable if Path(sys.executable).name.startswith("python") else "python3",
     str(ROOT / "bleliza_utilities" / "mcp_server.py"), "--port", str(port)],
    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

results = {}
errors = []


def rpc(msg):
    proc.stdin.write((json.dumps(msg) + "\n").encode())
    proc.stdin.flush()
    if "id" not in msg:
        return None
    return json.loads(proc.stdout.readline())


def call(_tool, **args):
    resp = rpc({"jsonrpc": "2.0", "id": _tool, "method": "tools/call",
                "params": {"name": _tool, "arguments": args}})
    res = resp["result"]
    text = res["content"][0]["text"]
    if res.get("isError"):
        return {"__error__": text}
    return json.loads(text)


def client():
    try:
        init = rpc({"jsonrpc": "2.0", "id": 0, "method": "initialize",
                    "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                               "clientInfo": {"name": "test", "version": "0"}}})
        results["init"] = init
        rpc({"jsonrpc": "2.0", "method": "notifications/initialized"})
        results["tools"] = rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        results["info"] = call("get_scene_info")
        results["colls"] = call("list_collections", root="Signs")
        results["lod"] = call("lod_report")
        results["objs_lod1"] = call("list_objects", lod=1)
        results["obj"] = call("get_object", name="SignA_LOD0")
        results["mats"] = call("list_materials", used_only=True)
        results["ops"] = call("list_bleliza_operators")
        results["run"] = call("run_bleliza_operator", idname="object.bleliza_select_lod_objects",
                              properties={"lod": 1}, active_collection="Signs")
        results["foreign"] = call("run_bleliza_operator", idname="object.delete")
        results["sel"] = call("select_objects", names=["Tree_LOD0", "Nope"], mode="REPLACE")
        results["py_off"] = call("execute_python", code="result = 1")
        prefs_flag.wait(10)
        results["py_on"] = call("execute_python",
                                code="print('hi')\nresult = sorted(o.name for o in C.selected_objects)")
        results["py_err"] = call("execute_python", code="raise ValueError('boom')")
        results["bad"] = call("get_object", name="Missing")
    except Exception as exc:  # pragma: no cover
        errors.append(repr(exc))
    finally:
        done.set()


done = threading.Event()
prefs_flag = threading.Event()
threading.Thread(target=client, daemon=True).start()
deadline = time.time() + 60
while not done.is_set() and time.time() < deadline:
    srv.process_jobs()
    if "py_off" in results and not prefs_flag.is_set():
        prefs.allow_python = True
        prefs_flag.set()
    time.sleep(0.01)

proc.stdin.close()
proc.wait(5)
mcp_bridge.stop_server()
bleliza_utilities.unregister()

# ---------------------------------------------------------------- checks
assert not errors, errors
assert done.is_set(), "client timed out"
assert results["init"]["result"]["protocolVersion"] == "2025-06-18"
tool_names = {t["name"] for t in results["tools"]["result"]["tools"]}
assert {"lod_report", "run_bleliza_operator", "execute_python"} <= tool_names, tool_names

info = results["info"]
assert info["objects_by_type"]["MESH"] == 5, info
assert info["python_execution_enabled"] is False

colls = results["colls"]
assert [c["name"] for c in colls["children"]][:2] == ["Sign_LOD0", "Sign_LOD1"], colls
assert colls["children"][1]["lod"] == 1 and colls["children"][1]["lod_base"] == "Sign"

lod = {g["base"]: g for g in results["lod"]["groups"]}
assert set(lod) == {"Sign", "Tree"}, lod
assert any("missing LOD2" in i for i in lod["Sign"]["issues"]), lod["Sign"]
assert any("LOD3 has not fewer tris" in i for i in lod["Sign"]["issues"]), lod["Sign"]
assert lod["Tree"]["issues"] == [], lod["Tree"]
assert lod["Sign"]["lods"]["LOD0"][0]["tris"] == 32

assert {o["name"] for o in results["objs_lod1"]["objects"]} == {"SignA_LOD1", "Tree_LOD1"}
assert results["obj"]["material_slots"][0]["material"] == "Roof_mat"
assert results["obj"]["faces"] == 16
assert [m["name"] for m in results["mats"]["materials"]] == ["Roof_mat"]

op_ids = {o["idname"] for o in results["ops"]["operators"]}
assert "object.bleliza_select_lod_objects" in op_ids, op_ids
assert not any(i.startswith("bleliza.bridge") for i in op_ids), op_ids

run = results["run"]
assert run["status"] == ["FINISHED"], run
assert set(run["selected_names"]) == {"SignA_LOD1", "Tree_LOD1"}, run
assert "not a BleLIZA operator" in results["foreign"]["__error__"]

sel = results["sel"]
assert sel["selected"] == ["Tree_LOD0"] and sel["not_found"] == ["Nope"], sel

assert "turned off" in results["py_off"]["__error__"]
assert results["py_on"]["result"] == ["Tree_LOD0"], results["py_on"]
assert results["py_on"]["printed"] == "hi\n"
assert "boom" in results["py_err"]["__error__"]
assert "Missing" in results["bad"]["__error__"]
assert "BleLIZA Claude Log" in bpy.data.texts

print("test_mcp_bridge: OK")
