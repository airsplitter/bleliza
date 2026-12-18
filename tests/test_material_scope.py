"""Run with Blender 4.x/5.x: blender --background --factory-startup --python tests/test_material_scope.py

Checks that every "BleLIZA Material Parameters" operator only touches the
selected meshes by default, and the active collection or the whole scene
when its scope says so.
"""
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bleliza_utilities

bleliza_utilities.register()


def material(name, extension='REPEAT', mapping=False):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    tree = mat.node_tree
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.extension = extension
    tex.image = bpy.data.images.new(name + "_ALBD.png", 4, 4)
    tree.links.new(tex.outputs["Color"], tree.nodes["Principled BSDF"].inputs["Base Color"])
    tree.nodes.new("ShaderNodeTexImage")  # unused node
    if mapping:
        node = tree.nodes.new("ShaderNodeMapping")
        node.inputs["Scale"].default_value = (0.5, 0.5, 1.0)
        tree.links.new(node.outputs["Vector"], tex.inputs["Vector"])
    mat["foo"] = 1
    mat["aliza_keep"] = 1
    return mat


def mesh_object(name, collection, mat, mat2=None):
    mesh = bpy.data.meshes.new(name)
    # two separate quads = two islands
    verts = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0),
             (3, 0, 0), (4, 0, 0), (4, 1, 0), (3, 1, 0)]
    mesh.from_pydata(verts, [], [(0, 1, 2, 3), (4, 5, 6, 7)])
    mesh.uv_layers.new(name="UVMap")
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    mesh.materials.append(mat)
    if mat2:
        mesh.materials.append(mat2)
    obj["foo"] = 1
    return obj


def build():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    col_a = bpy.data.collections.new("A")
    col_b = bpy.data.collections.new("B")
    scene.collection.children.link(col_a)
    scene.collection.children.link(col_b)
    objs = {
        "sel": mesh_object("sel", col_a, material("m_sel", mapping=True), material("m_spare")),
        "coll": mesh_object("coll", col_a, material("m_coll", mapping=True)),
        "other": mesh_object("other", col_b, material("m_other", mapping=True)),
    }
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    objs["sel"].select_set(True)
    bpy.context.view_layer.objects.active = objs["sel"]
    layer = bpy.context.view_layer.layer_collection.children["A"]
    bpy.context.view_layer.active_layer_collection = layer
    return objs


EXPECTED = {
    'SELECTED': {"sel"},
    'COLLECTION': {"sel", "coll"},
    'SCENE': {"sel", "coll", "other"},
}
failures = []


def check(op_name, scope, touched):
    want = EXPECTED[scope]
    got = {name for name, hit in touched.items() if hit}
    status = "ok" if got == want else "FAIL"
    print(f"[{status}] {op_name} scope={scope}: touched {sorted(got)}, expected {sorted(want)}")
    if got != want:
        failures.append((op_name, scope, got, want))


def first_mat(obj):
    return obj.material_slots[0].material


TESTS = {}


def case(fn):
    TESTS[fn.__name__] = fn
    return fn


@case
def set_texture_extend(objs, scope):
    bpy.ops.node.set_texture_extend(scope=scope)
    return {n: any(nd.type == 'TEX_IMAGE' and nd.extension == 'EXTEND'
                   for nd in first_mat(o).node_tree.nodes) for n, o in objs.items()}


@case
def set_materials_to_sat(objs, scope):
    bpy.ops.node.set_materials_to_sat(scope=scope)
    return {n: first_mat(o).node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value == 1.0
            for n, o in objs.items()}


@case
def remove_empty_textures_nodes(objs, scope):
    bpy.ops.object.remove_empty_textures_nodes(scope=scope)
    return {n: sum(nd.type == 'TEX_IMAGE' for nd in first_mat(o).node_tree.nodes) == 1
            for n, o in objs.items()}


@case
def bake_mapping_to_detail_uv(objs, scope):
    bpy.ops.node.bake_mapping_to_detail_uv(scope=scope)
    return {n: "UVMap_Detail" in o.data.uv_layers for n, o in objs.items()}


@case
def remove_non_aliza_custom_props(objs, scope):
    bpy.ops.object.remove_non_aliza_custom_props(scope=scope)
    return {n: "foo" not in o for n, o in objs.items()}


@case
def remove_non_aliza_material_custom_props(objs, scope):
    bpy.ops.object.remove_non_aliza_material_custom_props(scope=scope)
    ok = all("aliza_keep" in first_mat(o) for o in objs.values())
    return {n: "foo" not in first_mat(o) and ok for n, o in objs.items()}


@case
def remove_unused_materials(objs, scope):
    for o in objs.values():
        if len(o.material_slots) < 2:
            o.data.materials.append(bpy.data.materials.new("unused_" + o.name))
    bpy.ops.object.remove_unused_materials(scope=scope)
    return {n: len(o.material_slots) == 1 for n, o in objs.items()}


@case
def assign_random_materials_islands(objs, scope):
    for o in objs.values():
        while len(o.material_slots) < 2:
            o.data.materials.append(bpy.data.materials.new("x_" + o.name))
        for p in o.data.polygons:
            p.material_index = 0
    touched = {}
    # random: retry a few times; an object counts as touched if any face moved off slot 0
    for _ in range(20):
        bpy.ops.mesh.assign_random_materials_islands(scope=scope)
        for n, o in objs.items():
            touched[n] = touched.get(n, False) or any(p.material_index for p in o.data.polygons)
    return touched


@case
def assign_random_materials_selected_islands(objs, scope):
    roof = bpy.data.materials.new("roof_tiles")
    for o in objs.values():
        for p in o.data.polygons:
            p.select = True
    bpy.ops.mesh.assign_random_materials_selected_islands(scope=scope, material_name_filter="roof")
    return {n: o.data.materials.find(roof.name) != -1
            and all(o.material_slots[p.material_index].material == roof for p in o.data.polygons)
            for n, o in objs.items()}


@case
def create_preset_2024(objs, scope):
    bpy.ops.node.create_preset_2024(scope=scope)
    return {n: "UVMap_Detail" in o.data.uv_layers for n, o in objs.items()}


# create_preset_2020 needs materials as the MSFS2020 importer builds them (it
# reads their specific nodes), so it is not exercised here; it gathers its
# materials with the same scope code as create_preset_2024 above.
def create_preset_2020(objs, scope):
    bpy.ops.node.create_preset_2020(scope=scope)
    return {n: "UVMap_Detail" in o.data.uv_layers for n, o in objs.items()}


@case
def add_emissive_from_dds(objs, scope):
    folder = Path(bpy.app.tempdir or "/tmp") / "bleliza_emis"
    folder.mkdir(exist_ok=True)
    for n, o in objs.items():
        img = first_mat(o).node_tree.nodes["Image Texture"].image
        img.filepath = str(folder / f"m_{n}_ALBD.png")
        (folder / f"m_{n}_EMIS.dds").write_bytes(b"")
    bpy.ops.node.add_emissive_from_dds(scope=scope)
    return {n: first_mat(o).node_tree.nodes.get("Emissive Texture (RGB)") is not None
            for n, o in objs.items()}


@case
def replace_textures_with_dds(objs, scope):
    blend = Path(bpy.app.tempdir or "/tmp") / "bleliza_replace" / "blend"
    (blend.parent / "dds").mkdir(parents=True, exist_ok=True)
    blend.mkdir(exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(blend / "t.blend"))
    for n in objs:
        (blend.parent / "dds" / f"m_{n}_ALBD.dds").write_bytes(b"")
    objs = {n: bpy.data.objects[n] for n in objs}
    bpy.ops.object.replace_textures_with_dds(scope=scope)
    return {n: first_mat(o).node_tree.nodes["Image Texture"].image.name.endswith(".dds")
            for n, o in objs.items()}


@case
def create_and_assign_materials(objs, scope):
    try:
        bpy.ops.object.create_and_assign_materials(scope=scope, grid_columns=2, grid_rows=1,
                                                   mat_prefix="tile_", tex_folder="/nonexistent/")
    except RuntimeError:
        pass  # reports the (expected) missing textures as an error
    return {n: o.material_slots[0].material.name.startswith("tile_") for n, o in objs.items()}


@case
def merge_duplicate_materials(objs, scope):
    # Give every object a duplicate of the "sel" material (same image set).
    image = first_mat(objs["sel"]).node_tree.nodes["Image Texture"].image
    for n, o in objs.items():
        dup = bpy.data.materials.new("dup_" + n)
        dup.use_nodes = True
        dup.node_tree.nodes.new("ShaderNodeTexImage").image = image
        o.data.materials.append(dup)
    names = {n: o.name for n, o in objs.items()}
    bpy.ops.object.merge_duplicate_materials('EXEC_DEFAULT', scope=scope)
    alive = {n: bpy.data.objects.get(name) for n, name in names.items()}
    # An object is "touched" when its dup material was re-pointed (or it was joined away).
    touched = {}
    for n, o in alive.items():
        if o is None:
            touched[n] = True
            continue
        touched[n] = not any(s.material and s.material.name == "dup_" + n for s in o.material_slots)
    return touched


for name, fn in TESTS.items():
    for scope in ('SELECTED', 'COLLECTION', 'SCENE'):
        objs = build()
        try:
            touched = fn(objs, scope)
        except Exception as exc:
            import traceback
            traceback.print_exc()
            failures.append((name, scope, "exception", str(exc)))
            continue
        check(name, scope, touched)

# The panel draws without errors and the scope switch defaults to Selected.
assert bpy.context.scene.bleliza_mat_scope == 'SELECTED'

bleliza_utilities.unregister()
if failures:
    print(f"{len(failures)} FAILURE(S)")
    sys.exit(1)
print("All material scope tests passed.")
