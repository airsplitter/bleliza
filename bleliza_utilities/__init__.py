bl_info = {
    "name": "BleLIZA",
    "author": "Christoph Maschowski",
    "version": (1, 24),
    "blender": (2, 80, 0),
    "location": "Material Properties > My Material Tools",
    "description": "Adds image texture slots, materials generation and generates a node preset layout for ALIZA",
    "category": "Node",
}

import bpy
import importlib
from . import operators
from . import ui
from . import mcp_bridge

# Force reload of submodules to ensure new classes are picked up
importlib.reload(operators)
importlib.reload(ui)
importlib.reload(mcp_bridge)

classes = (
    operators.OBJECT_OT_bleliza_cleanup_meshes,
    operators.OBJECT_OT_bleliza_clear_custom_normals,
    operators.OBJECT_OT_bleliza_import_files_to_collections,
    operators.OBJECT_OT_bleliza_lod_collections_to_empties,
    operators.OBJECT_OT_bleliza_make_real_join_lods,
    operators.OBJECT_OT_bleliza_place_from_scenery_xml,
    operators.NODE_OT_create_preset_2020,
    operators.NODE_OT_create_preset_2024,
    operators.NODE_OT_replace_textures_script,
    operators.NODE_OT_remove_empty_textures_nodes_script,
    operators.NODE_OT_create_and_assign_materials,
    operators.NODE_OT_snap_islands_to_terrain,
    operators.NODE_OT_select_flat_islands,
    operators.OBJECT_OT_bleliza_set_custom_property,
    operators.NODE_OT_set_texture_extend,
    operators.NODE_OT_assign_random_materials_islands,
    operators.NODE_OT_assign_random_materials_selected_islands,
    operators.NODE_OT_set_materials_to_sat,
    operators.OBJECT_OT_merge_duplicate_materials,
    operators.OBJECT_OT_remove_unused_materials,
    operators.NODE_OT_bake_mapping_to_detail_uv,
    operators.BLELIZA_PG_lightmap_collection,
    operators.BLELIZA_PG_lightmap_settings,
    operators.OBJECT_OT_bleliza_lightmap_collection_add,
    operators.OBJECT_OT_bleliza_lightmap_collection_remove,
    operators.OBJECT_OT_bleliza_bake_emission_lightmap,
    operators.NODE_OT_add_emissive_from_dds,
    operators.OBJECT_OT_remove_non_aliza_custom_props,
    operators.OBJECT_OT_remove_non_aliza_material_custom_props,
    operators.OBJECT_OT_make_real_trees,
    operators.OBJECT_OT_bleliza_select_lod_objects,
    ui.BLELIZA_MATERIAL_PT_parent,
    ui.MATERIAL_PT_texture_preset_panel,
    ui.MATERIAL_PT_create_materials_panel,
    ui.BLELIZA_PT_object_tools,
)

def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_import.append(operators.menu_func_import_to_collections)
    
    bpy.types.Scene.bleliza_rows = bpy.props.IntProperty(
        name="Rows",
        description="Number of rows for the grid",
        default=10,
        min=1
    )
    bpy.types.Scene.bleliza_cols = bpy.props.IntProperty(
        name="Columns",
        description="Number of columns for the grid",
        default=10,
        min=1
    )
    
    bpy.types.Scene.bleliza_mat_prefix = bpy.props.StringProperty(
        name="Material Prefix",
        description="Prefix for the created material names",
        default="zrhGroundSwisstopo2022-8k_"
    )
    
    bpy.types.Scene.bleliza_tex_folder = bpy.props.StringProperty(
        name="Texture Folder",
        description="Folder containing the textures",
        default="//../dds/",
        subtype='DIR_PATH'
    )
    
    bpy.types.Scene.bleliza_tex_ext = bpy.props.StringProperty(
        name="Extension",
        description="File extension (e.g. .dds)",
        default=".dds"
    )
    
    bpy.types.Scene.bleliza_tex_name_prefix = bpy.props.StringProperty(
        name="Filename Prefix",
        description="Prefix before coordinates in filename",
        default=""
    )
    
    bpy.types.Scene.bleliza_tex_name_suffix = bpy.props.StringProperty(
        name="Filename Suffix",
        description="Suffix after coordinates but before extension",
        default=""
    )
    
    bpy.types.Scene.bleliza_terrain_obj = bpy.props.PointerProperty(
        name="Terrain Object",
        type=bpy.types.Object,
        description="Terrain object to snap to"
    )
    
    bpy.types.Scene.bleliza_mat_scope = bpy.props.EnumProperty(
        name="Apply To",
        description="Which objects the BleLIZA Material Parameters operations apply to",
        items=operators.MATERIAL_SCOPE_ITEMS,
        default='SELECTED',
    )

    bpy.types.Scene.bleliza_mat_filter = bpy.props.StringProperty(
        name="Materials Filter",
        description="Filter string for materials (e.g. 'roof')",
        default="roof"
    )
    
    bpy.types.Scene.bleliza_flat_threshold = bpy.props.FloatProperty(
        name="Flat Threshold",
        description="Max Z difference for an island to be selected",
        default=1.0,
        min=0.0
    )

    bpy.types.Scene.bleliza_emis_extra_suffixes = bpy.props.StringProperty(
        name="Extra Emissive Suffixes",
        description=(
            "Comma-separated extra emissive filename suffixes to try in addition to "
            "_EMIS, _lm, _EMISSION, _EM, _Emissive (e.g. '_glow,_LIGHT')"
        ),
        default="",
    )

    bpy.types.Scene.bleliza_lightmap_target = bpy.props.PointerProperty(
        name="Lightmap Target",
        type=bpy.types.Object,
        description="Mesh object that receives the baked emission lightmap",
        poll=lambda _self, obj: obj.type == 'MESH',
    )
    bpy.types.Scene.bleliza_lightmap = bpy.props.PointerProperty(
        type=operators.BLELIZA_PG_lightmap_settings,
    )

    mcp_bridge.register()

def unregister():
    mcp_bridge.unregister()
    bpy.types.TOPBAR_MT_file_import.remove(operators.menu_func_import_to_collections)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    
    del bpy.types.Scene.bleliza_rows
    del bpy.types.Scene.bleliza_cols
    del bpy.types.Scene.bleliza_mat_prefix
    del bpy.types.Scene.bleliza_tex_folder
    del bpy.types.Scene.bleliza_tex_ext
    del bpy.types.Scene.bleliza_tex_name_prefix
    del bpy.types.Scene.bleliza_tex_name_suffix
    del bpy.types.Scene.bleliza_terrain_obj
    del bpy.types.Scene.bleliza_mat_scope
    del bpy.types.Scene.bleliza_mat_filter
    del bpy.types.Scene.bleliza_flat_threshold
    del bpy.types.Scene.bleliza_emis_extra_suffixes
    del bpy.types.Scene.bleliza_lightmap_target
    del bpy.types.Scene.bleliza_lightmap

if __name__ == "__main__":
    register()
