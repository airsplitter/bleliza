"""Claude bridge: a local socket server inside Blender for the BleLIZA MCP server.

The listener thread only reads and writes JSON lines. Every command is queued
and runs on Blender's main thread from a bpy.app.timers callback, because bpy
is not thread-safe. The server binds to 127.0.0.1 only.

Wire format (one JSON object per line, UTF-8):
    request : {"id": 1, "command": "list_objects", "params": {...}}
    response: {"id": 1, "ok": true, "result": {...}}
              {"id": 1, "ok": false, "error": "message"}

The stdio MCP server that talks to this socket is mcp_server.py in this folder.
"""

import base64
import contextlib
import io
import json
import math
import os
import queue
import re
import socket
import sys
import tempfile
import threading
import time
import traceback

import bpy

BRIDGE_VERSION = 1
HOST = "127.0.0.1"
DEFAULT_PORT = 9877
REQUEST_TIMEOUT = 600.0      # seconds a client waits for a queued command
MAX_LINE_BYTES = 8 * 1024 * 1024
TIMER_INTERVAL = 0.05
LOG_TEXT_NAME = "BleLIZA Claude Log"

_DUP_TAIL_RE = re.compile(r"\.\d{3,}$")
_LOD_RE = re.compile(r"^(?P<base>.*?)[_\-\s.]?lod(?P<lod>\d+)$", re.IGNORECASE)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def parse_lod(name):
    """Return (base, lod) for names like 'Sign_LOD1' or 'Tree_lod2.001', else (name, None)."""
    stripped = _DUP_TAIL_RE.sub("", name)
    m = _LOD_RE.match(stripped)
    if not m or not m.group("base"):
        return stripped, None
    return m.group("base"), int(m.group("lod"))


def _safe(value, depth=0):
    """Convert Blender values into something json.dumps accepts."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return round(value, 6) if math.isfinite(value) else str(value)
    if isinstance(value, bpy.types.ID):
        return value.name
    if depth > 5:
        return str(value)
    if isinstance(value, dict):
        return {str(k): _safe(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted(str(v) for v in value)
    if hasattr(value, "to_dict"):           # IDPropertyGroup
        return _safe(value.to_dict(), depth + 1)
    if hasattr(value, "to_list"):           # IDPropertyArray
        return _safe(value.to_list(), depth + 1)
    if isinstance(value, bpy.types.bpy_prop_collection):
        return f"<{len(value)} items>"
    if isinstance(value, bpy.types.bpy_struct):
        name = getattr(value, "name", None)
        return name if isinstance(name, str) else str(value)
    if isinstance(value, (list, tuple)) or hasattr(value, "__len__"):
        try:
            if len(value) > 256:
                return f"<{len(value)} values>"
            return [_safe(v, depth + 1) for v in value]
        except TypeError:
            pass
    return str(value)


def _custom_props(idblock):
    out = {}
    for key in idblock.keys():
        if key.startswith("_") or key in {"cycles", "cycles_visibility"}:
            continue
        try:
            out[key] = _safe(idblock[key])
        except Exception:
            out[key] = "<unreadable>"
    return out


def _rna_props(struct, skip=()):
    out = {}
    for prop in struct.bl_rna.properties:
        ident = prop.identifier
        if ident in ("rna_type", "name", "type") or ident in skip or prop.type == 'COLLECTION':
            continue
        try:
            out[ident] = _safe(getattr(struct, ident))
        except Exception:
            continue
    return out


def _find_collection(name):
    if name in (None, "", "Scene Collection"):
        return bpy.context.scene.collection
    coll = bpy.data.collections.get(name)
    if coll is None:
        raise ValueError(f"Collection '{name}' not found")
    return coll


def _find_object(name):
    obj = bpy.data.objects.get(name)
    if obj is None:
        raise ValueError(f"Object '{name}' not found")
    return obj


def _descendant_collections(collection):
    for child in collection.children:
        yield child
        yield from _descendant_collections(child)


def _layer_collections():
    """Map collection name -> LayerCollection for the current view layer."""
    out = {}

    def walk(lc):
        out[lc.collection.name] = lc
        for child in lc.children:
            walk(child)

    walk(bpy.context.view_layer.layer_collection)
    return out


def _mesh_stats(obj):
    me = obj.data
    if obj.type != 'MESH' or me is None:
        return None
    return {
        "verts": len(me.vertices),
        "faces": len(me.polygons),
        "tris": len(me.loops) - 2 * len(me.polygons),
    }


def _is_visible(obj):
    try:
        return obj.visible_get()
    except Exception:
        return False


def _object_lod(obj):
    base, lod = parse_lod(obj.name)
    if lod is not None:
        return lod
    for coll in obj.users_collection:
        _, lod = parse_lod(coll.name)
        if lod is not None:
            return lod
    return None


def _context_override():
    wm = bpy.context.window_manager
    if wm is None:
        return {}
    for window in wm.windows:
        screen = window.screen
        for area in screen.areas:
            if area.type == 'VIEW_3D':
                region = next((r for r in area.regions if r.type == 'WINDOW'), None)
                return {"window": window, "screen": screen, "area": area, "region": region}
    if wm.windows:
        window = wm.windows[0]
        return {"window": window, "screen": window.screen}
    return {}


@contextlib.contextmanager
def _ui_context():
    """Give bpy.ops a window/area even though commands run from a timer."""
    kwargs = _context_override()
    if kwargs and hasattr(bpy.context, "temp_override"):
        with bpy.context.temp_override(**kwargs):
            yield
    else:
        yield


def _undo_push(message):
    try:
        with _ui_context():
            bpy.ops.ed.undo_push(message=message)
    except Exception:
        pass


def _prefs():
    addon = bpy.context.preferences.addons.get(__package__)
    return addon.preferences if addon else None


def _scene_snapshot():
    return set(o.name for o in bpy.data.objects)


def _scene_delta(before):
    after = _scene_snapshot()
    added = sorted(after - before)
    removed = sorted(before - after)
    sel = [o.name for o in bpy.context.selected_objects]
    active = bpy.context.view_layer.objects.active
    return {
        "objects_added": len(added),
        "objects_removed": len(removed),
        "added_names": added[:50],
        "removed_names": removed[:50],
        "selected_count": len(sel),
        "selected_names": sel[:50],
        "active_object": active.name if active else None,
    }


# --------------------------------------------------------------------------
# Inspection commands
# --------------------------------------------------------------------------

def cmd_get_scene_info():
    scene = bpy.context.scene
    view_layer = bpy.context.view_layer
    counts = {}
    for obj in scene.objects:
        counts[obj.type] = counts.get(obj.type, 0) + 1
    active = view_layer.objects.active
    prefs = _prefs()
    from . import bl_info
    return {
        "blender_version": bpy.app.version_string,
        "bleliza_version": ".".join(str(v) for v in bl_info["version"]),
        "bridge_version": BRIDGE_VERSION,
        "file": bpy.data.filepath or "<unsaved>",
        "unsaved_changes": bpy.data.is_dirty,
        "scene": scene.name,
        "scenes": [s.name for s in bpy.data.scenes],
        "view_layer": view_layer.name,
        "mode": bpy.context.mode,
        "unit_system": scene.unit_settings.system,
        "unit_scale": scene.unit_settings.scale_length,
        "frame_current": scene.frame_current,
        "object_count": len(scene.objects),
        "objects_by_type": counts,
        "collection_count": len(bpy.data.collections),
        "material_count": len(bpy.data.materials),
        "image_count": len(bpy.data.images),
        "active_object": active.name if active else None,
        "selected_count": len(bpy.context.selected_objects),
        "active_collection": view_layer.active_layer_collection.collection.name,
        "scene_custom_props": _custom_props(scene),
        "python_execution_enabled": bool(prefs and prefs.allow_python),
    }


def cmd_get_selection():
    view_layer = bpy.context.view_layer
    active = view_layer.objects.active
    selected = [o.name for o in bpy.context.selected_objects]
    return {
        "mode": bpy.context.mode,
        "active_object": active.name if active else None,
        "active_collection": view_layer.active_layer_collection.collection.name,
        "selected_count": len(selected),
        "selected": selected[:500],
        "truncated": len(selected) > 500,
    }


def cmd_list_collections(root=None, max_depth=None, include_objects=False):
    lcs = _layer_collections()
    root_coll = _find_collection(root)

    def node(coll, depth):
        base, lod = parse_lod(coll.name)
        lc = lcs.get(coll.name)
        entry = {
            "name": coll.name,
            "lod": lod,
            "lod_base": base if lod is not None else None,
            "objects": len(coll.objects),
            "objects_recursive": len(coll.all_objects),
            "excluded": bool(lc and lc.exclude),
            "hidden": bool(lc and lc.hide_viewport) or bool(getattr(coll, "hide_viewport", False)),
            "linked_library": coll.library.filepath if getattr(coll, "library", None) else None,
        }
        if include_objects:
            names = [o.name for o in coll.objects]
            entry["object_names"] = names[:200]
        if max_depth is not None and depth >= max_depth:
            entry["children_count"] = len(coll.children)
        else:
            entry["children"] = [node(c, depth + 1) for c in coll.children]
        return entry

    return node(root_coll, 0)


def cmd_lod_report(root=None, limit=200, offset=0):
    root_coll = _find_collection(root)
    groups = {}
    for coll in _descendant_collections(root_coll):
        base, lod = parse_lod(coll.name)
        if lod is None:
            continue
        verts = tris = meshes = instances = 0
        for obj in coll.all_objects:
            stats = _mesh_stats(obj)
            if stats:
                meshes += 1
                verts += stats["verts"]
                tris += stats["tris"]
            if obj.instance_type == 'COLLECTION' and obj.instance_collection:
                instances += 1
        group = groups.setdefault(base.lower(), {"base": base, "lods": {}})
        group["lods"].setdefault(lod, []).append({
            "collection": coll.name,
            "objects": len(coll.all_objects),
            "mesh_objects": meshes,
            "instance_empties": instances,
            "verts": verts,
            "tris": tris,
        })

    items = []
    issue_count = 0
    for key in sorted(groups):
        group = groups[key]
        lods = sorted(group["lods"])
        issues = []
        missing = [n for n in range(lods[0], lods[-1] + 1) if n not in group["lods"]] if lods else []
        if lods and lods[0] != 0:
            issues.append(f"no LOD0 (lowest is LOD{lods[0]})")
        if missing:
            issues.append("missing " + ", ".join(f"LOD{n}" for n in missing))
        prev = None
        for n in lods:
            entries = group["lods"][n]
            if len(entries) > 1:
                issues.append(f"LOD{n} has {len(entries)} collections")
            tris = sum(e["tris"] for e in entries)
            if sum(e["objects"] for e in entries) == 0:
                issues.append(f"LOD{n} is empty")
            if prev is not None and tris and tris >= prev[1]:
                issues.append(f"LOD{n} has not fewer tris than LOD{prev[0]} ({tris} >= {prev[1]})")
            if tris:
                prev = (n, tris)
        issue_count += bool(issues)
        items.append({
            "base": group["base"],
            "lods": {f"LOD{n}": group["lods"][n] for n in lods},
            "issues": issues,
        })
    return {
        "root": root_coll.name,
        "group_count": len(items),
        "groups_with_issues": issue_count,
        "offset": offset,
        "groups": items[offset:offset + limit],
    }


def _object_summary(obj, lcs=None):
    entry = {
        "name": obj.name,
        "type": obj.type,
        "data": obj.data.name if obj.data else None,
        "collections": [c.name for c in obj.users_collection],
        "lod": _object_lod(obj),
        "parent": obj.parent.name if obj.parent else None,
        "location": _safe(obj.matrix_world.translation),
        "dimensions": _safe(obj.dimensions),
        "materials": [s.material.name if s.material else None for s in obj.material_slots],
        "modifiers": [f"{m.name} ({m.type})" for m in obj.modifiers],
        "selected": obj.select_get() if obj.name in bpy.context.view_layer.objects else False,
        "visible": _is_visible(obj),
    }
    stats = _mesh_stats(obj)
    if stats:
        entry.update(stats)
    if obj.instance_type == 'COLLECTION' and obj.instance_collection:
        entry["instance_collection"] = obj.instance_collection.name
    return entry


def cmd_list_objects(collection=None, type=None, name_contains=None, name_regex=None,
                     lod=None, selected_only=False, visible_only=False,
                     material=None, limit=200, offset=0):
    if collection:
        objs = list(_find_collection(collection).all_objects)
    else:
        objs = list(bpy.context.scene.objects)
    rx = re.compile(name_regex, re.IGNORECASE) if name_regex else None
    needle = name_contains.lower() if name_contains else None
    wanted_type = type.upper() if type else None
    out = []
    for obj in objs:
        if wanted_type and obj.type != wanted_type:
            continue
        if needle and needle not in obj.name.lower():
            continue
        if rx and not rx.search(obj.name):
            continue
        if lod is not None and _object_lod(obj) != lod:
            continue
        if selected_only and not (obj.name in bpy.context.view_layer.objects and obj.select_get()):
            continue
        if visible_only and not _is_visible(obj):
            continue
        if material and not any(s.material and s.material.name == material for s in obj.material_slots):
            continue
        out.append(obj)
    out.sort(key=lambda o: o.name)
    return {
        "total": len(out),
        "offset": offset,
        "objects": [_object_summary(o) for o in out[offset:offset + limit]],
    }


def cmd_get_object(name):
    obj = _find_object(name)
    entry = _object_summary(obj)
    entry.update({
        "location_local": _safe(obj.location),
        "rotation_mode": obj.rotation_mode,
        "rotation_euler_deg": [round(math.degrees(a), 4) for a in obj.rotation_euler],
        "scale": _safe(obj.scale),
        "matrix_world": _safe(obj.matrix_world),
        "children": [c.name for c in obj.children],
        "hide_viewport": obj.hide_viewport,
        "hide_render": obj.hide_render,
        "hide_in_view_layer": obj.hide_get() if obj.name in bpy.context.view_layer.objects else None,
        "display_type": obj.display_type,
        "custom_props": _custom_props(obj),
        "material_slots": [
            {"material": s.material.name if s.material else None, "link": s.link}
            for s in obj.material_slots
        ],
        "modifiers": [
            dict(name=m.name, type=m.type, show_viewport=m.show_viewport,
                 show_render=m.show_render,
                 settings=_rna_props(m, skip=("show_viewport", "show_render", "is_active",
                                              "show_expanded", "show_in_editmode",
                                              "show_on_cage", "persistent_uid")),
                 inputs=_custom_props(m) if m.type == 'NODES' else None)
            for m in obj.modifiers
        ],
        "constraints": [f"{c.name} ({c.type})" for c in obj.constraints],
        "library": obj.library.filepath if obj.library else None,
    })
    if obj.type == 'MESH' and obj.data:
        me = obj.data
        entry["mesh"] = {
            "name": me.name,
            "users": me.users,
            "edges": len(me.edges),
            "uv_layers": [uv.name for uv in me.uv_layers],
            "color_attributes": [a.name for a in getattr(me, "color_attributes", [])],
            "shape_keys": [k.name for k in me.shape_keys.key_blocks] if me.shape_keys else [],
            "custom_props": _custom_props(me),
        }
    return entry


def _image_info(img):
    if img is None:
        return None
    path = bpy.path.abspath(img.filepath) if img.filepath else ""
    return {
        "name": img.name,
        "filepath": img.filepath,
        "exists": bool(img.packed_file) or (bool(path) and os.path.exists(path)),
        "packed": bool(img.packed_file),
        "size": list(img.size) if img.has_data else None,
        "colorspace": img.colorspace_settings.name,
    }


def _material_users():
    users = {}
    for obj in bpy.data.objects:
        for slot in obj.material_slots:
            if slot.material:
                users.setdefault(slot.material.name, set()).add(obj.name)
    return users


def cmd_list_materials(name_contains=None, used_only=False, limit=200, offset=0):
    users = _material_users()
    needle = name_contains.lower() if name_contains else None
    mats = [m for m in bpy.data.materials
            if (not needle or needle in m.name.lower()) and (not used_only or m.name in users)]
    mats.sort(key=lambda m: m.name)
    out = []
    for mat in mats[offset:offset + limit]:
        images = []
        node_count = 0
        if mat.node_tree:
            node_count = len(mat.node_tree.nodes)
            for node in mat.node_tree.nodes:
                if node.type == 'TEX_IMAGE':
                    info = _image_info(node.image) or {}
                    info["node"] = node.name
                    info["extension"] = node.extension
                    images.append(info)
        out.append({
            "name": mat.name,
            "users": mat.users,
            "object_count": len(users.get(mat.name, ())),
            "use_nodes": mat.use_nodes,
            "node_count": node_count,
            "image_textures": images,
            "blend_method": getattr(mat, "blend_method", None),
            "custom_props": _custom_props(mat),
        })
    return {"total": len(mats), "offset": offset, "materials": out}


def cmd_get_material(name, include_links=True):
    mat = bpy.data.materials.get(name)
    if mat is None:
        raise ValueError(f"Material '{name}' not found")
    users = sorted(_material_users().get(mat.name, ()))
    out = {
        "name": mat.name,
        "users": mat.users,
        "objects": users[:200],
        "use_nodes": mat.use_nodes,
        "custom_props": _custom_props(mat),
        "settings": _rna_props(mat, skip=("node_tree", "preview", "grease_pencil",
                                          "line_color", "lineart", "paint_active_slot",
                                          "texture_paint_images", "texture_paint_slots")),
        "nodes": [],
        "links": [],
    }
    if mat.node_tree:
        for node in mat.node_tree.nodes:
            entry = {
                "name": node.name,
                "type": node.type,
                "bl_idname": node.bl_idname,
                "label": node.label,
                "location": _safe(node.location),
                "inputs": {},
            }
            for sock in node.inputs:
                if sock.is_linked or not hasattr(sock, "default_value"):
                    continue
                entry["inputs"][sock.identifier] = _safe(sock.default_value)
            if node.type == 'TEX_IMAGE':
                entry["image"] = _image_info(node.image)
                entry["extension"] = node.extension
                entry["interpolation"] = node.interpolation
            if node.type == 'UVMAP':
                entry["uv_map"] = node.uv_map
            if node.type == 'GROUP' and node.node_tree:
                entry["group"] = node.node_tree.name
            out["nodes"].append(entry)
        if include_links:
            out["links"] = [
                f"{l.from_node.name}.{l.from_socket.identifier} -> {l.to_node.name}.{l.to_socket.identifier}"
                for l in mat.node_tree.links
            ]
    return out


def cmd_list_images(missing_only=False, limit=300, offset=0):
    imgs = []
    for img in sorted(bpy.data.images, key=lambda i: i.name):
        if img.type not in {'IMAGE', 'MULTILAYER'}:
            continue
        info = _image_info(img)
        info["users"] = img.users
        if missing_only and info["exists"]:
            continue
        imgs.append(info)
    return {"total": len(imgs), "offset": offset, "images": imgs[offset:offset + limit]}


# --------------------------------------------------------------------------
# Selection (mutating)
# --------------------------------------------------------------------------

def cmd_select_objects(names=None, name_regex=None, collection=None, mode="REPLACE", active=None):
    mode = (mode or "REPLACE").upper()
    if mode not in {"REPLACE", "ADD", "REMOVE"}:
        raise ValueError("mode must be REPLACE, ADD or REMOVE")
    view_layer = bpy.context.view_layer
    targets = []
    missing = []
    for name in names or []:
        obj = bpy.data.objects.get(name)
        if obj is None:
            missing.append(name)
        else:
            targets.append(obj)
    if name_regex or collection:
        pool = _find_collection(collection).all_objects if collection else bpy.context.scene.objects
        rx = re.compile(name_regex, re.IGNORECASE) if name_regex else None
        for obj in pool:
            if (rx is None or rx.search(obj.name)) and obj not in targets:
                targets.append(obj)

    if mode == "REPLACE":
        for obj in view_layer.objects:
            obj.select_set(False)
    changed = 0
    skipped = []
    for obj in targets:
        if obj.name not in view_layer.objects or not _is_visible(obj):
            skipped.append(obj.name)
            continue
        obj.select_set(mode != "REMOVE")
        changed += 1
    if active:
        view_layer.objects.active = _find_object(active)
    elif mode != "REMOVE" and changed and (view_layer.objects.active is None
                                          or not view_layer.objects.active.select_get()):
        view_layer.objects.active = next(o for o in targets if o.name not in skipped)
    result = cmd_get_selection()
    result.update({
        "changed": changed,
        "not_found": missing,
        "skipped_hidden_or_excluded": skipped[:100],
    })
    return result


def cmd_set_active_collection(name):
    coll = _find_collection(name)
    lc = _layer_collections().get(coll.name)
    if lc is None:
        raise ValueError(f"Collection '{name}' is not in the current view layer")
    bpy.context.view_layer.active_layer_collection = lc
    return {"active_collection": coll.name}


# --------------------------------------------------------------------------
# BleLIZA operators
# --------------------------------------------------------------------------

def _bleliza_operator_idnames():
    """bl_idnames of all registered operators defined by this add-on (bridge excluded)."""
    pkg = __package__
    own = __name__
    found = set()

    def walk(cls):
        for sub in cls.__subclasses__():
            yield sub
            yield from walk(sub)

    for cls in walk(bpy.types.Operator):
        mod = getattr(cls, "__module__", "") or ""
        if mod == own or not (mod == pkg or mod.startswith(pkg + ".")):
            continue
        idname = getattr(cls, "bl_idname", None)
        if idname and "." in idname and _op_from_idname(idname, strict=False) is not None:
            found.add(idname)
    return sorted(found)


def _op_from_idname(idname, strict=True):
    category, _, name = idname.partition(".")
    op = getattr(getattr(bpy.ops, category, None), name, None) if name else None
    if op is not None:
        try:
            op.get_rna_type()
        except Exception:
            op = None
    if op is None and strict:
        raise ValueError(f"Operator '{idname}' is not registered")
    return op


def _op_properties(op):
    props = []
    for prop in op.get_rna_type().properties:
        if prop.identifier == "rna_type":
            continue
        entry = {
            "name": prop.identifier,
            "type": prop.type,
            "label": prop.name,
            "description": prop.description,
        }
        if prop.type in {'BOOLEAN', 'INT', 'FLOAT', 'STRING'}:
            if getattr(prop, "is_array", False):
                entry["default"] = _safe(list(prop.default_array))
            else:
                entry["default"] = _safe(prop.default)
        if prop.type in {'INT', 'FLOAT'}:
            entry["min"] = _safe(prop.hard_min)
            entry["max"] = _safe(prop.hard_max)
        if prop.type == 'ENUM':
            entry["items"] = [i.identifier for i in prop.enum_items]
            entry["is_flag"] = prop.is_enum_flag
            entry["default"] = _safe(prop.default_flag if prop.is_enum_flag else prop.default)
        if getattr(prop, "subtype", 'NONE') not in ('NONE', None):
            entry["subtype"] = prop.subtype
        props.append(entry)
    return props


def cmd_list_bleliza_operators():
    out = []
    for idname in _bleliza_operator_idnames():
        op = _op_from_idname(idname)
        rna = op.get_rna_type()
        out.append({
            "idname": idname,
            "label": rna.name,
            "description": rna.description,
            "properties": _op_properties(op),
        })
    return {"operators": out}


def cmd_run_bleliza_operator(idname, properties=None, select=None, active_collection=None):
    allowed = _bleliza_operator_idnames()
    if idname not in allowed:
        raise ValueError(f"'{idname}' is not a BleLIZA operator. Call list_bleliza_operators "
                         f"for the available ones, or use execute_python for anything else.")
    if active_collection:
        cmd_set_active_collection(active_collection)
    if select:
        cmd_select_objects(names=select, mode="REPLACE")
    op = _op_from_idname(idname)
    before = _scene_snapshot()
    stdout = io.StringIO()
    with _ui_context():
        if not op.poll():
            active = bpy.context.view_layer.objects.active
            raise RuntimeError(
                f"{idname} cannot run in the current context (poll failed). "
                f"Mode: {bpy.context.mode}, active object: {active.name if active else None}, "
                f"selected: {len(bpy.context.selected_objects)}")
        with contextlib.redirect_stdout(stdout):
            status = op('EXEC_DEFAULT', **(properties or {}))
    result = {"status": sorted(status), "printed": stdout.getvalue()[-8000:]}
    result.update(_scene_delta(before))
    return result


# --------------------------------------------------------------------------
# Python execution (guarded), undo and screenshot
# --------------------------------------------------------------------------

def _log_code(code):
    prefs = _prefs()
    if prefs is not None and not prefs.log_python:
        return
    text = bpy.data.texts.get(LOG_TEXT_NAME) or bpy.data.texts.new(LOG_TEXT_NAME)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    text.write(f"\n# ---- Claude, {stamp} ----\n{code.rstrip()}\n")


def cmd_execute_python(code):
    prefs = _prefs()
    if not (prefs and prefs.allow_python):
        raise PermissionError(
            "Python execution is turned off. The user can turn on 'Allow Python Execution' "
            "in Blender: 3D View sidebar > BleLIZA > Claude Bridge.")
    import mathutils
    _log_code(code)
    namespace = {"bpy": bpy, "C": bpy.context, "D": bpy.data, "mathutils": mathutils,
                 "result": None, "__name__": "__bleliza_claude__"}
    before = _scene_snapshot()
    stdout = io.StringIO()
    with _ui_context(), contextlib.redirect_stdout(stdout):
        exec(compile(code, "<claude>", "exec"), namespace)
    out = {"printed": stdout.getvalue()[-20000:], "result": _safe(namespace.get("result"))}
    out.update(_scene_delta(before))
    return out


def cmd_undo(steps=1, redo=False):
    done = 0
    with _ui_context():
        for _ in range(max(1, int(steps))):
            try:
                (bpy.ops.ed.redo if redo else bpy.ops.ed.undo)()
                done += 1
            except RuntimeError as exc:
                if done == 0:
                    raise RuntimeError(f"{'Redo' if redo else 'Undo'} failed: {exc}")
                break
    return {"steps_done": done, "redo": bool(redo)}


def cmd_get_viewport_screenshot(max_size=1200):
    kwargs = _context_override()
    if "area" not in kwargs:
        raise RuntimeError("No 3D Viewport is open")
    path = os.path.join(tempfile.gettempdir(), f"bleliza_claude_{os.getpid()}.png")
    with bpy.context.temp_override(**kwargs):
        bpy.ops.screen.screenshot_area(filepath=path)
    img = bpy.data.images.load(path, check_existing=False)
    try:
        w, h = img.size
        if max_size and max(w, h) > max_size:
            factor = max_size / max(w, h)
            img.scale(max(1, int(w * factor)), max(1, int(h * factor)))
            img.filepath_raw = path
            img.file_format = 'PNG'
            img.save()
        size = list(img.size)
    finally:
        bpy.data.images.remove(img)
    with open(path, "rb") as fh:
        data = base64.b64encode(fh.read()).decode("ascii")
    try:
        os.remove(path)
    except OSError:
        pass
    return {"mime_type": "image/png", "width": size[0], "height": size[1], "image_base64": data}


# name -> (function, mutating)
COMMANDS = {
    "ping": (lambda: {"pong": True, "bridge_version": BRIDGE_VERSION}, False),
    "get_scene_info": (cmd_get_scene_info, False),
    "get_selection": (cmd_get_selection, False),
    "list_collections": (cmd_list_collections, False),
    "lod_report": (cmd_lod_report, False),
    "list_objects": (cmd_list_objects, False),
    "get_object": (cmd_get_object, False),
    "list_materials": (cmd_list_materials, False),
    "get_material": (cmd_get_material, False),
    "list_images": (cmd_list_images, False),
    "list_bleliza_operators": (cmd_list_bleliza_operators, False),
    "get_viewport_screenshot": (cmd_get_viewport_screenshot, False),
    "select_objects": (cmd_select_objects, True),
    "set_active_collection": (cmd_set_active_collection, True),
    "run_bleliza_operator": (cmd_run_bleliza_operator, True),
    "execute_python": (cmd_execute_python, True),
    "undo": (cmd_undo, False),
}


def dispatch(command, params=None):
    """Run one command on the main thread. Returns the response dict (without id)."""
    entry = COMMANDS.get(command)
    if entry is None:
        return {"ok": False, "error": f"Unknown command '{command}'"}
    func, mutating = entry
    try:
        if mutating:
            _undo_push(f"Before Claude: {command}")
        result = func(**(params or {}))
        return {"ok": True, "result": result}
    except TypeError as exc:
        return {"ok": False, "error": f"Bad parameters for {command}: {exc}"}
    except Exception as exc:
        tb = traceback.format_exc(limit=6)
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "traceback": tb[-4000:]}


# --------------------------------------------------------------------------
# Socket server
# --------------------------------------------------------------------------

class _Job:
    __slots__ = ("command", "params", "done", "response")

    def __init__(self, command, params):
        self.command = command
        self.params = params
        self.done = threading.Event()
        self.response = None


class BridgeServer:
    def __init__(self, port):
        self.port = port
        self.jobs = queue.Queue()
        self.running = False
        self.clients = 0
        self.last_command = ""
        self.last_error = ""
        self.commands_run = 0
        self._sock = None
        self._thread = None

    # -- listener thread (no bpy access here) ------------------------------
    def start(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if os.name != "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((HOST, self.port))
        sock.listen(4)
        sock.settimeout(0.5)
        self._sock = sock
        self.running = True
        self._thread = threading.Thread(target=self._accept_loop, name="bleliza-bridge", daemon=True)
        self._thread.start()

    def stop(self):
        self.running = False
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        # Fail anything still queued so waiting clients return.
        while True:
            try:
                job = self.jobs.get_nowait()
            except queue.Empty:
                break
            job.response = {"ok": False, "error": "Bridge stopped"}
            job.done.set()

    def _accept_loop(self):
        while self.running:
            try:
                conn, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            if addr[0] not in ("127.0.0.1", "::1"):
                conn.close()
                continue
            threading.Thread(target=self._client_loop, args=(conn,), daemon=True).start()

    def _client_loop(self, conn):
        self.clients += 1
        try:
            conn.settimeout(None)
            buf = b""
            while self.running:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                buf += chunk
                if len(buf) > MAX_LINE_BYTES:
                    self._send(conn, {"id": None, "ok": False, "error": "Request too large"})
                    break
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if line.strip():
                        self._send(conn, self._handle_line(line))
        except OSError:
            pass
        finally:
            self.clients -= 1
            try:
                conn.close()
            except OSError:
                pass

    def _handle_line(self, line):
        try:
            req = json.loads(line.decode("utf-8"))
            command = req["command"]
            params = req.get("params") or {}
            if not isinstance(params, dict):
                raise ValueError("params must be an object")
        except Exception as exc:
            return {"id": None, "ok": False, "error": f"Bad request: {exc}"}
        job = _Job(command, params)
        self.jobs.put(job)
        if not job.done.wait(REQUEST_TIMEOUT):
            return {"id": req.get("id"), "ok": False,
                    "error": f"Blender did not answer within {int(REQUEST_TIMEOUT)} s "
                             f"(it may be busy; the command may still run)"}
        resp = dict(job.response)
        resp["id"] = req.get("id")
        return resp

    @staticmethod
    def _send(conn, payload):
        try:
            data = json.dumps(payload, default=str).encode("utf-8") + b"\n"
        except Exception as exc:
            data = json.dumps({"id": payload.get("id"), "ok": False,
                               "error": f"Result not serializable: {exc}"}).encode("utf-8") + b"\n"
        conn.sendall(data)

    # -- main thread --------------------------------------------------------
    def process_jobs(self, budget=0.2):
        """Run queued commands. Called from the timer on Blender's main thread."""
        start = time.monotonic()
        while time.monotonic() - start < budget:
            try:
                job = self.jobs.get_nowait()
            except queue.Empty:
                break
            self.last_command = job.command
            job.response = dispatch(job.command, job.params)
            self.commands_run += 1
            if not job.response.get("ok"):
                self.last_error = job.response.get("error", "")
            job.done.set()
            _tag_redraw()


_server = None


def _tag_redraw():
    wm = bpy.context.window_manager
    if wm is None:
        return
    for window in wm.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def _timer():
    if _server is None or not _server.running:
        return None
    try:
        _server.process_jobs()
    except Exception:
        traceback.print_exc()
    return TIMER_INTERVAL


def server():
    return _server


def start_server(port=None):
    global _server
    if _server is not None and _server.running:
        return _server
    prefs = _prefs()
    port = port or (prefs.port if prefs else DEFAULT_PORT)
    srv = BridgeServer(port)
    srv.start()
    _server = srv
    if not bpy.app.timers.is_registered(_timer):
        bpy.app.timers.register(_timer, first_interval=TIMER_INTERVAL, persistent=True)
    print(f"BleLIZA Claude bridge listening on {HOST}:{port}")
    return srv


def stop_server():
    global _server
    if _server is not None:
        _server.stop()
        _server = None
    if bpy.app.timers.is_registered(_timer):
        bpy.app.timers.unregister(_timer)


# --------------------------------------------------------------------------
# Claude config snippets
# --------------------------------------------------------------------------

def mcp_server_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_server.py")


def python_path():
    return sys.executable


def claude_desktop_config(port):
    return json.dumps({
        "mcpServers": {
            "bleliza-blender": {
                "command": python_path(),
                "args": [mcp_server_path(), "--port", str(port)],
            }
        }
    }, indent=2)


def claude_code_command(port):
    return (f'claude mcp add --scope user bleliza-blender -- "{python_path()}" '
            f'"{mcp_server_path()}" --port {port}')


# --------------------------------------------------------------------------
# UI: preferences, operators, panel
# --------------------------------------------------------------------------

class BLELIZA_AddonPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    port: bpy.props.IntProperty(
        name="Port", description="Local port of the Claude bridge (127.0.0.1 only)",
        default=DEFAULT_PORT, min=1024, max=65535)
    auto_start: bpy.props.BoolProperty(
        name="Start Bridge with Blender",
        description="Start the Claude bridge when the add-on is enabled", default=False)
    allow_python: bpy.props.BoolProperty(
        name="Allow Python Execution",
        description=("Let Claude run arbitrary Python in this Blender session. "
                     "An undo step is pushed before each run"),
        default=False)
    log_python: bpy.props.BoolProperty(
        name="Log Python to Text Editor",
        description=f"Append every script Claude runs to the '{LOG_TEXT_NAME}' text block",
        default=True)

    def draw(self, context):
        layout = self.layout
        layout.label(text="Claude Bridge (MCP)")
        row = layout.row()
        row.prop(self, "port")
        row.prop(self, "auto_start")
        row = layout.row()
        row.prop(self, "allow_python")
        row.prop(self, "log_python")
        layout.operator("bleliza.bridge_copy_config", text="Copy Claude Desktop Config").target = 'DESKTOP'
        layout.operator("bleliza.bridge_copy_config", text="Copy Claude Code Command").target = 'CODE'


class BLELIZA_OT_bridge_start(bpy.types.Operator):
    bl_idname = "bleliza.bridge_start"
    bl_label = "Start Claude Bridge"
    bl_description = "Start the local socket server that the BleLIZA MCP server connects to"

    def execute(self, context):
        try:
            srv = start_server()
        except OSError as exc:
            self.report({'ERROR'}, f"Could not start the bridge: {exc}")
            return {'CANCELLED'}
        self.report({'INFO'}, f"Claude bridge listening on {HOST}:{srv.port}")
        return {'FINISHED'}


class BLELIZA_OT_bridge_stop(bpy.types.Operator):
    bl_idname = "bleliza.bridge_stop"
    bl_label = "Stop Claude Bridge"
    bl_description = "Stop the local Claude bridge server"

    def execute(self, context):
        stop_server()
        self.report({'INFO'}, "Claude bridge stopped")
        return {'FINISHED'}


class BLELIZA_OT_bridge_copy_config(bpy.types.Operator):
    bl_idname = "bleliza.bridge_copy_config"
    bl_label = "Copy Claude Config"
    bl_description = "Copy the MCP config for Claude Desktop or the setup command for Claude Code"

    target: bpy.props.EnumProperty(items=[
        ('DESKTOP', "Claude Desktop", "JSON for claude_desktop_config.json"),
        ('CODE', "Claude Code", "Command for 'claude mcp add'"),
    ])

    def execute(self, context):
        prefs = _prefs()
        port = prefs.port if prefs else DEFAULT_PORT
        text = claude_desktop_config(port) if self.target == 'DESKTOP' else claude_code_command(port)
        context.window_manager.clipboard = text
        print(text)
        self.report({'INFO'}, "Copied to clipboard (also printed to the system console)")
        return {'FINISHED'}


class BLELIZA_PT_claude_bridge(bpy.types.Panel):
    bl_label = "Claude Bridge"
    bl_idname = "BLELIZA_PT_claude_bridge"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "BleLIZA"

    def draw(self, context):
        layout = self.layout
        prefs = _prefs()
        srv = _server
        col = layout.column(align=True)
        if srv is not None and srv.running:
            col.label(text=f"Listening on {HOST}:{srv.port}", icon='LINKED')
            col.label(text=f"Clients: {srv.clients}   Commands: {srv.commands_run}")
            if srv.last_command:
                col.label(text=f"Last: {srv.last_command}")
            if srv.last_error:
                col.label(text=f"Error: {srv.last_error[:60]}", icon='ERROR')
            layout.operator("bleliza.bridge_stop", icon='PAUSE')
        else:
            col.label(text="Stopped", icon='UNLINKED')
            layout.operator("bleliza.bridge_start", icon='PLAY')
        if prefs is not None:
            layout.prop(prefs, "port")
            layout.prop(prefs, "allow_python")
            if prefs.allow_python:
                layout.prop(prefs, "log_python")
        layout.separator()
        layout.label(text="Setup:")
        row = layout.row(align=True)
        row.operator("bleliza.bridge_copy_config", text="Desktop Config").target = 'DESKTOP'
        row.operator("bleliza.bridge_copy_config", text="Code Command").target = 'CODE'


classes = (
    BLELIZA_AddonPreferences,
    BLELIZA_OT_bridge_start,
    BLELIZA_OT_bridge_stop,
    BLELIZA_OT_bridge_copy_config,
    BLELIZA_PT_claude_bridge,
)


def _auto_start():
    prefs = _prefs()
    if prefs is not None and prefs.auto_start:
        try:
            start_server()
        except OSError as exc:
            print(f"BleLIZA Claude bridge could not start: {exc}")
    return None


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    if not bpy.app.background:
        bpy.app.timers.register(_auto_start, first_interval=1.0)


def unregister():
    stop_server()
    if bpy.app.timers.is_registered(_auto_start):
        bpy.app.timers.unregister(_auto_start)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
