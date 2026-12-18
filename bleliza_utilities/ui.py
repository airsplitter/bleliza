import bpy
from .operators import _LIGHTMAP_SETTINGS

# Custom parent panel to group our tools
def _scoped(layout, idname, text, scene):
    """Add a Material Parameters operator button that follows the scope switch."""
    op = layout.operator(idname, text=text)
    op.scope = scene.bleliza_mat_scope
    return op


# Custom parent panel to group our tools
class BLELIZA_MATERIAL_PT_parent(bpy.types.Panel):
    bl_label = "BleLIZA Material Parameters"
    bl_idname = "BLELIZA_MATERIAL_PT_parent"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "material"
    
    def draw(self, context):
        layout = self.layout
        scene = context.scene

        layout.label(text="Apply To:")
        layout.row().prop(scene, "bleliza_mat_scope", expand=True)
        layout.separator()

        layout.label(text="Material Tools:")
        _scoped(layout, "object.remove_unused_materials", "Remove Unused Materials", scene)
        _scoped(layout, "object.merge_duplicate_materials", "Merge Duplicate Materials", scene)

        layout.separator()
        layout.label(text="Custom Properties:")
        _scoped(layout, "object.remove_non_aliza_custom_props", "Remove Non-ALIZA Custom Props from Objects", scene)
        _scoped(layout, "object.remove_non_aliza_material_custom_props", "Remove Non-ALIZA Custom Props from Materials", scene)

# Panel nested inside our custom parent panel
class MATERIAL_PT_texture_preset_panel(bpy.types.Panel):
    bl_label = "Texture Preset"
    bl_idname = "MATERIAL_PT_texture_preset_panel"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "material"
    bl_parent_id = "BLELIZA_MATERIAL_PT_parent"  # Nest under our custom panel

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        _scoped(layout, "node.create_preset_2020", "Generate ALIZA Texture Preset from MSFS2020 Shader Mess ;-)", scene)
        _scoped(layout, "node.create_preset_2024", "Generate ALIZA Texture Preset from MSFS2024 Shader Mess ;-)", scene)

        layout.separator()
        layout.label(text="Add Emissive Texture (already converted materials):")
        layout.prop(scene, "bleliza_emis_extra_suffixes", text="Extra Suffixes")
        op_emis = _scoped(layout, "node.add_emissive_from_dds", "Add Emissive from DDS", scene)
        op_emis.extra_suffixes = scene.bleliza_emis_extra_suffixes

        layout.separator()
        _scoped(layout, "object.replace_textures_with_dds", "Replace Textures", scene)
        _scoped(layout, "object.remove_empty_textures_nodes", "Remove empty textures nodes", scene)
        _scoped(layout, "node.set_texture_extend", "Set Texture Extension to EXTEND", scene)
        _scoped(layout, "mesh.assign_random_materials_islands", "Assign Random Materials to Islands", scene)
        _scoped(layout, "node.set_materials_to_sat", "Set materials to SAT", scene)
        _scoped(layout, "node.bake_mapping_to_detail_uv", "Bake Mapping Node → Detail UV", scene)
        
        layout.separator()
        layout.label(text="Materials Filter:")
        layout.prop(scene, "bleliza_mat_filter", text="Filter")
        op_roof = _scoped(layout, "mesh.assign_random_materials_selected_islands", "Assign Filtered Materials to Selected Islands", scene)
        op_roof.material_name_filter = scene.bleliza_mat_filter

# Panel for creating materials
class MATERIAL_PT_create_materials_panel(bpy.types.Panel):
    bl_label = "Create Materials"
    bl_idname = "MATERIAL_PT_create_materials_panel"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "material"
    bl_parent_id = "BLELIZA_MATERIAL_PT_parent"  # Nest under our custom panel

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        
        col = layout.column()
        col.prop(scene, "bleliza_cols", text="Columns")
        col.prop(scene, "bleliza_rows", text="Rows")
        
        col.separator()
        col.label(text="Naming:")
        col.prop(scene, "bleliza_mat_prefix", text="Mat Prefix")
        col.prop(scene, "bleliza_tex_folder", text="Folder")
        col.prop(scene, "bleliza_tex_name_prefix", text="File Prefix")
        col.prop(scene, "bleliza_tex_name_suffix", text="File Suffix")
        col.prop(scene, "bleliza_tex_ext", text="Extension")
        
        col.separator()
        op = _scoped(col, "object.create_and_assign_materials", "Create & Assign Materials", scene)
        op.grid_columns = scene.bleliza_cols
        op.grid_rows = scene.bleliza_rows
        op.mat_prefix = scene.bleliza_mat_prefix
        op.tex_folder = scene.bleliza_tex_folder
        op.tex_ext = scene.bleliza_tex_ext
        op.tex_name_prefix = scene.bleliza_tex_name_prefix
        op.tex_name_suffix = scene.bleliza_tex_name_suffix

# Panel for object tools
class BLELIZA_PT_object_tools(bpy.types.Panel):
    bl_label = "BleLIZA Object Tools"
    bl_idname = "BLELIZA_PT_object_tools"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "object"

    def draw(self, context):
        layout = self.layout
        scene = context.scene

        layout.label(text="Import:")
        layout.operator("object.bleliza_import_files_to_collections", icon='FILE_FOLDER')
        layout.operator("object.bleliza_lod_collections_to_empties", icon='OUTLINER_OB_GROUP_INSTANCE')
        layout.operator("object.bleliza_place_from_scenery_xml", icon='WORLD')
        layout.separator()

        layout.label(text="Emission Lightmap:")
        layout.prop(scene, "bleliza_lightmap_target", text="Target")
        settings = scene.bleliza_lightmap
        col = layout.column(align=True)
        hidden = {"lamp_power_factor" if settings.lamp_power_mode == 'SET' else "lamp_power"}
        if not settings.override_lamp_color:
            hidden.add("lamp_color")
        for name in _LIGHTMAP_SETTINGS:
            if name not in hidden:
                col.prop(settings, name)

        box = layout.box()
        box.label(text="Limit to Collections (empty = whole scene):")
        for index, item in enumerate(settings.collections):
            row = box.row(align=True)
            row.prop(item, "collection", text="")
            row.operator("object.bleliza_lightmap_collection_remove",
                         text="", icon='X').index = index
        box.operator("object.bleliza_lightmap_collection_add", icon='ADD')
        op = layout.operator("object.bleliza_bake_emission_lightmap", icon='LIGHT_SUN')
        for name in _LIGHTMAP_SETTINGS:
            setattr(op, name, getattr(settings, name))
        layout.separator()

        layout.label(text="LODs (Active Collection):")
        layout.operator("object.bleliza_make_real_join_lods", icon='MOD_BUILD')
        layout.separator()

        layout.label(text="Mesh Cleanup (Selected):")
        layout.operator("object.bleliza_cleanup_meshes")
        layout.operator("object.bleliza_clear_custom_normals", icon='NORMALS_VERTEX_FACE')
        layout.separator()
        
        layout.label(text="Snap Islands:")
        layout.prop(scene, "bleliza_terrain_obj")
        
        op = layout.operator("object.snap_islands_to_terrain", text="Snap Islands to Terrain")
        if scene.bleliza_terrain_obj:
            op.terrain_name = scene.bleliza_terrain_obj.name
            
        layout.separator()
        layout.label(text="Selection:")
        layout.prop(scene, "bleliza_flat_threshold")
        
        op_sel = layout.operator("mesh.select_flat_islands", text="Select Flat Z Islands")
        op_sel.threshold = scene.bleliza_flat_threshold

        layout.separator()
        layout.label(text="Select objects from LOD Collections")
        row = layout.row(align=True)
        for lod in range(5):
            row.operator("object.bleliza_select_lod_objects", text=f"LOD{lod}").lod = lod
        
        layout.separator()
        layout.label(text="Custom Properties (Scene-wide):")
        layout.operator("object.remove_non_aliza_custom_props",
                        text="Remove Non-ALIZA Custom Props from All Objects").scope = 'SCENE'
        layout.separator()
        layout.label(text="Custom Properties:")
        
        # 1. Add shadow=0 to all
        op = layout.operator("object.bleliza_set_custom_property", text="Add Shadow=0 (All)")
        op.prop_name = "aliza_cast_shadow"
        op.prop_value = 0
        op.target = 'ALL'
        op.overwrite = False
        
        # 2. Set shadow=1 to selected
        op = layout.operator("object.bleliza_set_custom_property", text="Set Shadow=1 (Selected)")
        op.prop_name = "aliza_cast_shadow"
        op.prop_value = 1
        op.target = 'SELECTED'
        op.overwrite = True
        
        # 3. Set marking=1 to selected
        op = layout.operator("object.bleliza_set_custom_property", text="Set Marking=1 (Selected)")
        op.prop_name = "aliza_marking"
        op.prop_value = 1
        op.target = 'SELECTED'
        op.overwrite = True
        
        # 4. Set tree=1 to selected
        op = layout.operator("object.bleliza_set_custom_property", text="Set Tree=1 (Selected)")
        op.prop_name = "aliza_tree"
        op.prop_value = 1
        op.target = 'SELECTED'
        op.overwrite = True
        
        # 5. Set layer=0 to selected
        op = layout.operator("object.bleliza_set_custom_property", text="Set Layer=0 (Selected)")
        op.prop_name = "aliza_layer"
        op.prop_value = 0
        op.target = 'SELECTED'
        op.overwrite = True

        layout.separator()
        layout.label(text="Geometry Nodes Trees:")
        layout.operator("object.make_real_trees", text="Make real trees")
