"""Run with Blender 3.6 or 4.x: blender --background --factory-startup --python tests/test_mesh_cleanup.py"""
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bleliza_utilities


def mesh_object(name, near=0.00005, far=0.0002):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0),
                      (near, 0, 0), (far, 0, 0)], [], [(0, 1, 2)])
    if hasattr(mesh, "use_auto_smooth"):  # Blender < 4.1
        mesh.use_auto_smooth = True
    mesh.polygons[0].use_smooth = True
    mesh.normals_split_custom_set([(1, 0, 0)] * len(mesh.loops))
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def loop_normals(mesh):
    if hasattr(mesh, "calc_normals_split"):  # Blender < 4.1
        mesh.calc_normals_split()
        return [loop.normal for loop in mesh.loops]
    return [n.vector for n in mesh.corner_normals]


def select(*objects, active=None):
    for obj in bpy.context.selected_objects:
        obj.select_set(False)
    for obj in objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = active or objects[0]


bleliza_utilities.register()
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)
first = mesh_object('First')
second = mesh_object('Second')
untouched = mesh_object('Unselected')
empty = bpy.data.objects.new('Empty', None)
bpy.context.collection.objects.link(empty)
shared = bpy.data.objects.new('Shared', first.data)
bpy.context.collection.objects.link(shared)
select(first, second, shared, empty, active=empty)
assert bpy.ops.object.bleliza_cleanup_meshes() == {'FINISHED'}
assert bpy.context.mode == 'OBJECT'
assert bpy.context.view_layer.objects.active == empty
assert set(bpy.context.selected_objects) == {first, second, shared, empty}
for obj in (first, second):
    assert len(obj.data.vertices) == 4, obj.name
    assert all(n.z > 0.999 for n in loop_normals(obj.data)), obj.name
    assert not obj.data.has_custom_normals, obj.name
assert len(untouched.data.vertices) == 5
assert untouched.data.has_custom_normals
print('PASS: multiple meshes, shared data, skipped empty, preserved selection, '
      'normals reset, custom normals cleared')

# A centimeter scene must still merge vertices separated by 0.00005 m.
bpy.context.scene.unit_settings.system = 'METRIC'
bpy.context.scene.unit_settings.scale_length = 0.01
scaled = mesh_object('Centimeters', near=0.005, far=0.02)
select(scaled)
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='DESELECT')
assert bpy.ops.object.bleliza_cleanup_meshes() == {'FINISHED'}
assert bpy.context.mode == 'OBJECT'
assert len(scaled.data.vertices) == 4
print('PASS: scene units, Edit Mode entry, selecting all, Object Mode exit')

# Clear Custom Normals: every selected mesh, shared data once, others kept.
a = mesh_object('ClearA')
b = mesh_object('ClearB')
keep = mesh_object('ClearKeep')
linked = bpy.data.objects.new('ClearLinked', a.data)
bpy.context.collection.objects.link(linked)
select(a, b, linked, empty, active=empty)
assert bpy.ops.object.bleliza_clear_custom_normals() == {'FINISHED'}
assert not a.data.has_custom_normals and not b.data.has_custom_normals
assert keep.data.has_custom_normals
assert all(n.z > 0.999 for n in loop_normals(a.data))
assert set(bpy.context.selected_objects) == {a, b, linked, empty}
assert bpy.context.view_layer.objects.active == empty
assert bpy.ops.object.bleliza_clear_custom_normals() == {'FINISHED'}  # Already clean.
print('PASS: Clear Custom Normals on selected meshes, unselected kept')

c = mesh_object('ClearEdit')
select(c)
bpy.ops.object.mode_set(mode='EDIT')
assert bpy.ops.object.bleliza_clear_custom_normals() == {'FINISHED'}
assert bpy.context.mode == 'EDIT_MESH'
bpy.ops.object.mode_set(mode='OBJECT')
assert not c.data.has_custom_normals
print('PASS: Clear Custom Normals from Edit Mode')

select(empty)
assert not bpy.ops.object.bleliza_cleanup_meshes.poll()
assert not bpy.ops.object.bleliza_clear_custom_normals.poll()
bleliza_utilities.unregister()
print('PASS: no mesh selection, registration and unregistration')
