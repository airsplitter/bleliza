"""Run with Blender 3.6: blender --background --factory-startup --python tests/test_bake_emission_lightmap.py"""
import sys
import tempfile
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bleliza_utilities


def brightness(image):
    pixels = image.pixels[:]
    return max(sum(pixels[i:i + 3]) / 3 for i in range(0, len(pixels), 4))


bleliza_utilities.register()
scene = bpy.context.scene
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)
scene.render.engine = 'BLENDER_EEVEE'
world = scene.world
world.use_nodes = True
world.node_tree.nodes["Background"].inputs["Color"].default_value = (1, 1, 1, 1)

bpy.ops.mesh.primitive_plane_add(size=4)
ground = bpy.context.object
ground.name = "Ground"
ground_mat = bpy.data.materials.new("Ground")
ground_mat.use_nodes = True
# A black surface must still receive the full light in its lightmap.
ground_mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0, 0, 0, 1)
ground.data.materials.append(ground_mat)

bpy.ops.mesh.primitive_cube_add(size=0.5, location=(0, 0, 0.5))
lamp_box = bpy.context.object
glow = bpy.data.materials.new("Glow")
glow.use_nodes = True
bsdf = glow.node_tree.nodes["Principled BSDF"]
(bsdf.inputs.get("Emission Color") or bsdf.inputs["Emission"]).default_value = (1, 0.5, 0.2, 1)
bsdf.inputs["Emission Strength"].default_value = 20.0
lamp_box.data.materials.append(glow)

sun_data = bpy.data.lights.new("Sun", 'SUN')
sun = bpy.data.objects.new("Sun", sun_data)
scene.collection.objects.link(sun)
bpy.context.view_layer.objects.active = lamp_box
lamp_box.select_set(True)

op = bpy.ops.object.bleliza_bake_emission_lightmap
assert not op.poll()
scene.bleliza_lightmap_target = ground
assert op.poll()
assert scene.bleliza_lightmap.resolution == 1024 and scene.bleliza_lightmap.emission_only

common = dict(resolution=32, samples=8, margin=2, denoise=False)
scene.cycles.samples = 7
scene.cycles.diffuse_bounces = 5
assert op(**common) == {'FINISHED'}
image = bpy.data.images["Ground_Lightmap"]
assert image.packed_file is not None
lit = brightness(image)
assert lit > 0.05, lit
assert scene.render.engine == 'BLENDER_EEVEE' and scene.world == world
assert scene.cycles.samples == 7 and scene.cycles.diffuse_bounces == 5
assert not sun.hide_render and bsdf.inputs["Emission Strength"].default_value == 20.0
assert bpy.context.view_layer.objects.active == lamp_box
assert set(bpy.context.selected_objects) == {lamp_box}
assert ground.material_slots[0].material == ground_mat
assert ground.material_slots[0].link == 'DATA'
assert not any(m.name.startswith("BleLIZA Lightmap Bake") for m in bpy.data.materials)
print("PASS: emission bake on a black surface, packed image, scene and materials restored")

# A material that shows the lightmap keeps showing it after a re-bake.
show = ground_mat.node_tree.nodes.new("ShaderNodeTexImage")
show.image = image
assert op(emission_scale=0.0, **common) == {'FINISHED'}
assert show.image.name == "Ground_Lightmap"
assert brightness(show.image) < 1e-4, brightness(show.image)
assert bsdf.inputs["Emission Strength"].default_value == 20.0
print("PASS: emission only ignores world and sun, re-bake replaces image")

assert op(emission_only=False, emission_scale=0.0, **common) == {'FINISHED'}
assert brightness(bpy.data.images["Ground_Lightmap"]) > 0.05
print("PASS: world and lamps included when Emission Only is off")

# Denoising keeps the light; Light Range leaves out the far emitter.
assert op(**dict(common, denoise=True)) == {'FINISHED'}
assert brightness(bpy.data.images["Ground_Lightmap"]) > 0.05
assert "BleLIZA Lightmap Denoise" not in bpy.data.scenes
lamp_box.location.x = 100.0
assert op(light_range=10.0, **common) == {'FINISHED'}
assert brightness(bpy.data.images["Ground_Lightmap"]) < 1e-4
assert not lamp_box.hide_render
lamp_box.location.x = 0.0
print("PASS: denoise, light range, Cycles settings restored")

# Limit to Collections: only the chosen collections (and the target) take part.
lamps = bpy.data.collections.new("Lamps")
other = bpy.data.collections.new("Other")
scene.collection.children.link(lamps)
scene.collection.children.link(other)
lamps.objects.link(lamp_box)
limit = scene.bleliza_lightmap.collections
limit.add().collection = other
assert op(**common) == {'FINISHED'}
assert brightness(bpy.data.images["Ground_Lightmap"]) < 1e-4
assert not lamp_box.hide_render
limit.add().collection = lamps
assert op(**common) == {'FINISHED'}
assert brightness(bpy.data.images["Ground_Lightmap"]) > 0.05
# A chosen collection that is only instanced by an empty still lights the target.
scene.collection.children.unlink(lamps)
instancer = bpy.data.objects.new("LampsInstance", None)
instancer.instance_type = 'COLLECTION'
instancer.instance_collection = lamps
other.objects.link(instancer)
limit.clear()
limit.add().collection = lamps
assert op(**common) == {'FINISHED'}
assert brightness(bpy.data.images["Ground_Lightmap"]) > 0.05
assert not instancer.hide_render
limit.clear()

# Override Lamps: a 0 W lamp inside an instanced collection lights the target.
glow.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"].default_value = 0.0
dark = bpy.data.lights.new("Dark", 'POINT')
dark.energy = 0.0
dark_obj = bpy.data.objects.new("DarkLamp", dark)
dark_obj.location = (0, 0, 1)
lamps.objects.link(dark_obj)
assert op(**common) == {'FINISHED'}
assert brightness(bpy.data.images["Ground_Lightmap"]) < 1e-4
assert op(override_lamps=True, lamp_power=500.0, **common) == {'FINISHED'}
assert brightness(bpy.data.images["Ground_Lightmap"]) > 0.05
assert dark.energy == 0.0
# The original lamp adds nothing: only the override power counts.
dark.energy = 5000.0
assert op(override_lamps=True, lamp_power=0.0, **common) == {'FINISHED'}
assert brightness(bpy.data.images["Ground_Lightmap"]) < 1e-4
# Multiply: the lamp's own power times the factor; factor 0 is dark.
assert op(override_lamps=True, lamp_power_mode='MULTIPLY', lamp_power_factor=0.0,
          **common) == {'FINISHED'}
assert brightness(bpy.data.images["Ground_Lightmap"]) < 1e-4
assert op(override_lamps=True, lamp_power_mode='MULTIPLY', lamp_power_factor=0.5,
          **common) == {'FINISHED'}
assert brightness(bpy.data.images["Ground_Lightmap"]) > 0.05
# Override Lamp Color: a pure red lamp leaves green and blue dark.
dark.color = (1.0, 1.0, 1.0)
assert op(override_lamps=True, lamp_power=500.0, override_lamp_color=True,
          lamp_color=(1.0, 0.0, 0.0), **common) == {'FINISHED'}
px = bpy.data.images["Ground_Lightmap"].pixels[:]
assert max(px[0::4]) > 0.05 and max(px[1::4]) < 1e-4 and max(px[2::4]) < 1e-4
assert tuple(dark.color) == (1.0, 1.0, 1.0)
assert not instancer.hide_render and dark.energy == 5000.0
assert not any(c.name.endswith(" (bake)") for c in bpy.data.collections)
assert "BleLIZA Lightmap Lamps (temporary)" not in bpy.data.collections
assert not any(o.name.startswith("BleLIZA Bake Lamp") for o in bpy.data.objects)
glow.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"].default_value = 20.0
bpy.data.objects.remove(dark_obj)
print("PASS: override lamps in instanced collections")

scene.collection.children.link(lamps)
bpy.data.objects.remove(instancer)
print("PASS: limit to collections, instanced collections")

with tempfile.TemporaryDirectory() as tmp:
    assert op(save_folder=tmp, file_name="ground_lm.png", float_buffer=True,
              image_name="GroundLM", **common) == {'FINISHED'}
    saved = bpy.data.images["GroundLM"]
    assert (Path(tmp) / "ground_lm.exr").exists() and saved.source == 'FILE' and saved.is_float
    print("PASS: float lightmap saved as OpenEXR")
    assert op(save_folder=tmp, file_name="lightmap-bake.png", **common) == {'FINISHED'}
    assert (Path(tmp) / "lightmap-bake.png").exists()
    assert op(save_folder=tmp, **common) == {'FINISHED'}
    assert (Path(tmp) / "Ground_Lightmap.png").exists()
    print("PASS: file name with extension, empty file name uses image name")

empty_target = bpy.data.objects.new("NoUV", bpy.data.meshes.new("NoUV"))
scene.collection.objects.link(empty_target)
scene.bleliza_lightmap_target = empty_target
try:
    op(**common)
except RuntimeError as exc:
    assert "no UV map" in str(exc), exc
else:
    raise AssertionError("target without UV map was baked")
print("PASS: target without UV map is refused")

bleliza_utilities.unregister()
print("PASS: registration and unregistration")
