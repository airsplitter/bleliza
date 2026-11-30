#!/usr/bin/env python3
"""BleLIZA MCP server: connects Claude Desktop / Claude Code to a running Blender.

Blender side: enable the BleLIZA add-on and press Start in
3D View > Sidebar (N) > BleLIZA > Claude Bridge.

This script speaks MCP (JSON-RPC 2.0, one message per line) on stdin/stdout
and forwards each tool call to the bridge socket on 127.0.0.1. It uses only
the Python standard library, so Blender's bundled Python can run it:

    <blender python> mcp_server.py [--host 127.0.0.1] [--port 9877] [--timeout 600]

The environment variables BLELIZA_BRIDGE_HOST / BLELIZA_BRIDGE_PORT work too.
Nothing in this file imports bpy.
"""

import argparse
import itertools
import json
import os
import socket
import sys

SERVER_NAME = "bleliza-blender"
SERVER_VERSION = "1.0.0"
SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")

INSTRUCTIONS = """\
Tools for the Blender scene that is open in the user's Blender, through the BleLIZA add-on
(airport scenery prepared for ALIZA). Start with get_scene_info. Collections and objects
often carry LOD suffixes (Name_LOD0, Name_lod2.001); lod_report groups them and flags
gaps and LODs that are not reduced. Large scenes: use limit/offset and filters.
To change the scene prefer run_bleliza_operator (see list_bleliza_operators for ids and
properties). Every changing call pushes an undo step first, and undo reverts it.
execute_python only works when the user turned it on in Blender; assign a JSON-friendly
value to `result` to return data. Tell the user what you changed."""


def _schema(props=None, required=()):
    return {"type": "object", "properties": props or {}, "required": list(required),
            "additionalProperties": False}


_LIMIT = {"type": "integer", "minimum": 1, "maximum": 2000, "description": "Max items (default 200)"}
_OFFSET = {"type": "integer", "minimum": 0, "description": "Items to skip, for paging"}
_RO = {"readOnlyHint": True, "openWorldHint": False}
_RW = {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}

TOOLS = [
    {
        "name": "get_scene_info",
        "description": "Overview of the open Blender file: version, file path, scene, mode, "
                       "object counts by type, active object and collection, selection count, "
                       "units, scene custom properties, and whether Python execution is allowed.",
        "inputSchema": _schema(),
        "annotations": _RO,
    },
    {
        "name": "get_selection",
        "description": "Selected objects, active object, active collection and current mode.",
        "inputSchema": _schema(),
        "annotations": _RO,
    },
    {
        "name": "list_collections",
        "description": "Collection tree from a root (default: the scene collection) with parsed "
                       "LOD suffix, object counts, exclude/hide state and linked library.",
        "inputSchema": _schema({
            "root": {"type": "string", "description": "Collection name to start from"},
            "max_depth": {"type": "integer", "minimum": 0, "description": "Stop descending at this depth"},
            "include_objects": {"type": "boolean", "description": "Also list direct object names"},
        }),
        "annotations": _RO,
    },
    {
        "name": "lod_report",
        "description": "Group collections below a root by base name and LOD number "
                       "(Sign_LOD0, Sign_LOD1 ...) with object, vertex and triangle counts. "
                       "Flags missing LOD0, gaps, duplicates, empty LODs and LODs that do not "
                       "have fewer triangles than the previous one.",
        "inputSchema": _schema({
            "root": {"type": "string", "description": "Collection to search below (default: whole scene)"},
            "limit": _LIMIT, "offset": _OFFSET,
        }),
        "annotations": _RO,
    },
    {
        "name": "list_objects",
        "description": "Objects with type, collections, LOD, parent, world location, dimensions, "
                       "materials, modifiers, vertex/face/triangle counts and selection state. "
                       "All filters combine.",
        "inputSchema": _schema({
            "collection": {"type": "string", "description": "Only objects in this collection (recursive)"},
            "type": {"type": "string", "description": "MESH, EMPTY, CURVE, LIGHT, CAMERA ..."},
            "name_contains": {"type": "string", "description": "Case-insensitive substring"},
            "name_regex": {"type": "string", "description": "Case-insensitive regular expression"},
            "lod": {"type": "integer", "minimum": 0, "description": "LOD number from the object or its collection name"},
            "material": {"type": "string", "description": "Only objects using this material"},
            "selected_only": {"type": "boolean"},
            "visible_only": {"type": "boolean"},
            "limit": _LIMIT, "offset": _OFFSET,
        }),
        "annotations": _RO,
    },
    {
        "name": "get_object",
        "description": "Full details of one object: transforms, parent/children, collections, "
                       "material slots, every modifier setting (including Geometry Nodes inputs), "
                       "constraints, custom properties, mesh stats, UV maps, color attributes.",
        "inputSchema": _schema({"name": {"type": "string"}}, ["name"]),
        "annotations": _RO,
    },
    {
        "name": "list_materials",
        "description": "Materials with user counts, node count, image textures (path, exists, "
                       "size, colour space, extension) and custom properties.",
        "inputSchema": _schema({
            "name_contains": {"type": "string"},
            "used_only": {"type": "boolean", "description": "Only materials assigned to an object"},
            "limit": _LIMIT, "offset": _OFFSET,
        }),
        "annotations": _RO,
    },
    {
        "name": "get_material",
        "description": "One material's node tree: nodes with unlinked input values, image "
                       "textures, UV map nodes, groups, and all links.",
        "inputSchema": _schema({
            "name": {"type": "string"},
            "include_links": {"type": "boolean"},
        }, ["name"]),
        "annotations": _RO,
    },
    {
        "name": "list_images",
        "description": "Image datablocks with file path, whether the file exists, packed state, "
                       "size and users. missing_only finds broken texture paths.",
        "inputSchema": _schema({
            "missing_only": {"type": "boolean"},
            "limit": _LIMIT, "offset": _OFFSET,
        }),
        "annotations": _RO,
    },
    {
        "name": "get_viewport_screenshot",
        "description": "PNG screenshot of the first open 3D Viewport.",
        "inputSchema": _schema({
            "max_size": {"type": "integer", "minimum": 128, "maximum": 4096,
                         "description": "Longest side in pixels (default 1200)"},
        }),
        "annotations": _RO,
    },
    {
        "name": "select_objects",
        "description": "Change the selection by names, a name regex and/or a collection. "
                       "mode REPLACE (default), ADD or REMOVE. Hidden or excluded objects are "
                       "skipped and reported. Pushes an undo step first.",
        "inputSchema": _schema({
            "names": {"type": "array", "items": {"type": "string"}},
            "name_regex": {"type": "string"},
            "collection": {"type": "string", "description": "Select objects of this collection (recursive)"},
            "mode": {"type": "string", "enum": ["REPLACE", "ADD", "REMOVE"]},
            "active": {"type": "string", "description": "Object to make active"},
        }),
        "annotations": _RW,
    },
    {
        "name": "set_active_collection",
        "description": "Make a collection active in the Outliner. Several BleLIZA tools, such as "
                       "Select LOD Objects, work below the active collection.",
        "inputSchema": _schema({"name": {"type": "string"}}, ["name"]),
        "annotations": _RW,
    },
    {
        "name": "list_bleliza_operators",
        "description": "All operators the installed BleLIZA add-on provides (LOD selection, LOD "
                       "import, mesh cleanup, material and texture tools, custom properties ...) "
                       "with their properties, types, defaults and enum items.",
        "inputSchema": _schema(),
        "annotations": _RO,
    },
    {
        "name": "run_bleliza_operator",
        "description": "Run a BleLIZA operator by idname (for example "
                       "object.bleliza_select_lod_objects with {\"lod\": 1}). Optionally set the "
                       "active collection and/or the selection first. Pushes an undo step first. "
                       "Returns the operator status, printed output and what changed "
                       "(objects added/removed, selection).",
        "inputSchema": _schema({
            "idname": {"type": "string"},
            "properties": {"type": "object", "description": "Operator properties"},
            "select": {"type": "array", "items": {"type": "string"},
                       "description": "Object names to select (replacing the selection) first"},
            "active_collection": {"type": "string", "description": "Collection to make active first"},
        }, ["idname"]),
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": False},
    },
    {
        "name": "execute_python",
        "description": "Run Python inside Blender (bpy, C=bpy.context, D=bpy.data, mathutils are "
                       "available). Only works when the user turned on 'Allow Python Execution' "
                       "in the Claude Bridge panel. Assign a JSON-friendly value to `result` to "
                       "return it; print() output is returned too. Pushes an undo step first. "
                       "Prefer the inspection tools and BleLIZA operators when they fit.",
        "inputSchema": _schema({"code": {"type": "string"}}, ["code"]),
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": False},
    },
    {
        "name": "undo",
        "description": "Undo (or redo) steps in Blender, for example to revert the last tool call.",
        "inputSchema": _schema({
            "steps": {"type": "integer", "minimum": 1, "maximum": 50},
            "redo": {"type": "boolean"},
        }),
        "annotations": _RW,
    },
]

_TOOL_NAMES = {t["name"] for t in TOOLS}


class BridgeError(Exception):
    pass


class Bridge:
    def __init__(self, host, port, timeout):
        self.host = host
        self.port = port
        self.timeout = timeout
        self._ids = itertools.count(1)

    def call(self, command, params):
        req_id = next(self._ids)
        payload = json.dumps({"id": req_id, "command": command, "params": params}).encode("utf-8") + b"\n"
        try:
            sock = socket.create_connection((self.host, self.port), timeout=5)
        except OSError as exc:
            raise BridgeError(
                f"Cannot reach Blender on {self.host}:{self.port} ({exc}). In Blender, open "
                f"3D View > Sidebar (N) > BleLIZA > Claude Bridge and press Start, and check "
                f"that the port matches.")
        try:
            sock.settimeout(self.timeout)
            sock.sendall(payload)
            buf = b""
            while b"\n" not in buf:
                chunk = sock.recv(1 << 20)
                if not chunk:
                    raise BridgeError("Blender closed the connection")
                buf += chunk
        except socket.timeout:
            raise BridgeError(f"No answer from Blender within {self.timeout} s")
        finally:
            sock.close()
        return json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))


def _tool_result(resp):
    if not resp.get("ok"):
        text = resp.get("error", "Unknown error")
        if resp.get("traceback"):
            text += "\n\n" + resp["traceback"]
        return {"content": [{"type": "text", "text": text}], "isError": True}
    result = resp.get("result")
    if isinstance(result, dict) and "image_base64" in result:
        meta = {k: v for k, v in result.items() if k != "image_base64"}
        return {"content": [
            {"type": "image", "data": result["image_base64"], "mimeType": result.get("mime_type", "image/png")},
            {"type": "text", "text": json.dumps(meta)},
        ]}
    return {"content": [{"type": "text", "text": json.dumps(result, indent=1, ensure_ascii=False)}]}


def handle(bridge, msg):
    """Return the JSON-RPC response for one message, or None for notifications."""
    method = msg.get("method")
    msg_id = msg.get("id")
    if msg_id is None:
        return None  # notification (initialized, cancelled, ...)
    params = msg.get("params") or {}

    def ok(result):
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    def err(code, message):
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}

    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
        return ok({
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": INSTRUCTIONS,
        })
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method == "tools/call":
        name = params.get("name")
        if name not in _TOOL_NAMES:
            return err(-32602, f"Unknown tool: {name}")
        args = params.get("arguments") or {}
        try:
            resp = bridge.call(name, args)
        except BridgeError as exc:
            return ok({"content": [{"type": "text", "text": str(exc)}], "isError": True})
        except Exception as exc:  # malformed reply etc.
            return ok({"content": [{"type": "text", "text": f"Bridge error: {exc}"}], "isError": True})
        return ok(_tool_result(resp))
    if method in ("resources/list", "prompts/list"):
        return ok({method.split("/")[0]: []})
    return err(-32601, f"Method not found: {method}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default=os.environ.get("BLELIZA_BRIDGE_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("BLELIZA_BRIDGE_PORT", "9877")))
    parser.add_argument("--timeout", type=float, default=600.0,
                        help="Seconds to wait for Blender per tool call")
    args = parser.parse_args(argv)
    bridge = Bridge(args.host, args.port, args.timeout)

    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    for raw in stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line.decode("utf-8"))
        except ValueError as exc:
            response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
        else:
            if isinstance(msg, list):  # batch (older protocol versions)
                response = [r for r in (handle(bridge, m) for m in msg) if r is not None] or None
            else:
                response = handle(bridge, msg)
        if response is not None:
            stdout.write(json.dumps(response, ensure_ascii=False).encode("utf-8") + b"\n")
            stdout.flush()


if __name__ == "__main__":
    main()
