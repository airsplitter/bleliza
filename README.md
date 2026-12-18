# bleliza
Blender 3.6 add-on for material conversion tasks, texture and mesh operations, and scene optimizations to prepare airport scenes for ALIZA by ATRiCS

Select mesh objects, then open **Object Properties > BleLIZA Object Tools >
Merge by Distance & Reset Vectors**. The routine enters Edit Mode, selects all
visible geometry, merges vertices at 0.0001 m, resets normal vectors, clears the
custom split normals data that Reset Vectors creates (it only bloats the file),
and returns to Object Mode. A popup reports merged vertices per mesh and skipped objects.
The same summary is written to Blender's Info log and the system console.

Object selection and the active object are preserved. Non-mesh objects and
linked read-only meshes are skipped. Hidden geometry stays hidden and is not
processed, matching Blender's Select All behavior. Shared mesh data is processed
once and affects all its instances, including unselected instances. The merge
distance respects scene units and uses mesh-local coordinates, just like the
native Edit Mode operation; object transforms are not applied. Use Undo to revert.

**Clear Custom Normals** (same panel) removes custom split normals data from all
selected mesh objects, like Blender's *Mesh Data > Clear Custom Split Normals
Data* but for the whole selection at once. Shared mesh data is cleared once;
non-mesh and linked read-only objects are skipped. Works in Object and Edit Mode.

## Material Parameters: Apply To

Every button in **Material Properties > BleLIZA Material Parameters** (including
the Texture Preset and Create Materials subpanels) follows the **Apply To**
switch at the top of the panel:

- **Selected** (default): only the selected mesh objects and their materials.
- **Active Collection**: every mesh object in the active collection (the one
  highlighted in the Outliner), including its child collections.
- **Scene**: every mesh object in the current scene.

A material shared with an object outside the scope is still changed, since it
is one material. Merge Duplicate Materials only re-points and joins objects in
scope, and keeps a duplicate that objects outside the scope still use. Remove
Non-ALIZA Custom Props from Objects covers every object type in scope (empties
too). Replace Textures updates old-style image textures only in Scene mode.
Create & Assign Materials runs on every mesh in scope that has exactly
Columns x Rows faces and skips the others.

### Batch cleanup of many .blend files

`scripts/batch_clean_normals.py` runs the same merge by distance, reset vectors
and clear custom normals on every mesh in every `.blend` file of a folder,
headless and without the add-on installed. On Windows, edit the paths in
`scripts/batch_clean_normals.bat` and double-click it, or run:

```
blender.exe -b --factory-startup --python scripts\batch_clean_normals.py -- --input D:\scenes --output D:\scenes_clean --recursive
```

Use `--dry-run` first to get a report without saving, `--output DIR` to write
cleaned copies (originals untouched; a stopped run can be restarted and skips
finished files), or `--in-place` to overwrite with a `.blend1` backup. A CSV
report lists per file the meshes, custom normals cleared, vertices merged and
the size before and after. A file that fails is logged and the run continues.

## Import files to collections

**File > Import > Directory to Collections (BleLIZA)**, or **Object Properties >
BleLIZA Object Tools > Import Files to Collections**, opens a directory browser.
Every supported file in the chosen directory gets its own new collection, named
after the file, containing all objects from that file:

- `.blend`: every object stored in the file is appended, including objects that
  are not linked to any scene there. Parenting, modifiers and materials are kept.
- FBX, OBJ, glTF/GLB, STL and PLY: imported with Blender's importer, then moved
  from the active collection into the new collection.

Options in the browser sidebar: include subdirectories, keep the file extension
in the collection name, reuse existing materials, and choose the file types.

**Reuse Existing Materials** (on by default): when an imported material arrives
as `Name.001` because `Name` already existed before that file was imported, its
users are switched to the existing `Name` and the copy is deleted, together
with new images that only the copy used. This also applies between files of the
same run. Materials are matched by name only; the existing one wins. The currently open `.blend`,
hidden files and other extensions are skipped. A file that fails to import is
listed in the summary and gets no collection; if it failed after creating
objects, those objects stay in its collection and the file is reported as
partially imported. Duplicate collection names get Blender's `.001` suffix.

## LOD collections to empties

**File > Import > LOD Collections to Empties (BleLIZA)**, or **Object Properties >
BleLIZA Object Tools > LOD Collections to Empties**, opens a `.blend` file
browser. All collections of the chosen file are loaded and grouped by their name
without the `_LOD<n>` suffix. Blender cannot parent a collection to an object,
so each collection becomes a collection-instance empty under a plain parent
empty:

```
ENGM_TaxiSigns_268                (plain empty)
├── ENGM_TaxiSigns_268_LOD0       (instance of collection ENGM_TaxiSigns_268_LOD0)
├── ENGM_TaxiSigns_268_LOD1
└── ENGM_TaxiSigns_268_LOD2
```

Options in the browser sidebar:

- **Link** (on): linked collections are read-only and follow changes to the
  source file. Turn it off to append editable copies.
- **Skip Container Collections** (on): collections that hold only other
  collections are skipped, so their LODs are not instanced twice.
- **LOD Pattern**: case-insensitive regular expression; group `base` names the
  parent empty, optional group `lod` sorts the LODs numerically.
- **Target Collection**: collection for the new empties, created if missing;
  empty means the active collection.
- **Empty Size**: display size of the new empties.

Collections without an LOD suffix still get a parent empty with one instance.
All empties are placed at the world origin. Running it again creates a second
set of empties with `.001` names. If an exporter ignores collection instances,
use **Object > Apply > Make Instances Real** on the instance empties.

## Make real and join LODs

**Object Properties > BleLIZA Object Tools > Make Real & Join LODs** works on
the active collection (including its child collections). It makes every linked
or instanced object real and local, then joins all meshes with the same LOD
suffix into one object per suffix, for example `Airport_LOD0`, `Airport_LOD1`
and `Airport_LOD2` for the collection `Airport`. The joined objects are placed
at the world origin; every part keeps its world position.

- Collection instances (for example the empties of **LOD Collections to
  Empties**), nested instances, directly linked objects and plain mesh objects
  are all included.
- The LOD suffix is read from the object name, then from the name of the
  collection the object is in, then from the instanced collection and the
  instance empty. `Pole` in collection `Sign_LOD0` therefore joins `LOD0`.
- Meshes without an LOD suffix are made real but not joined.

Options in the dialog:

- **LOD Pattern**: case-insensitive regular expression for the suffix; the
  optional group `lod` holds the number, so `_LOD00` and `_lod0` both join `LOD0`.
- **Reuse Materials by Name** (on): a linked material uses the local material
  with the same name if there is one, otherwise it is made local once and that
  copy is reused. `Name.001` duplicates are replaced by `Name` everywhere and
  deleted. Linked images and node groups of the materials are made local the
  same way. Slots with the same material are merged.
- **Remove Instance Empties** (on): deletes the instance empties that were made
  real and parent empties left without children. Instance empties that also
  instance non-mesh objects (lights, empties) are kept.

Modifiers of instanced objects are not applied; the joined mesh uses the
original mesh data. Instances of hidden collections are not evaluated and are
listed in the summary. Use Undo to revert.

## Place objects from scenery XML

**File > Import > Scenery XML Positions (BleLIZA)**, or **Object Properties >
BleLIZA Object Tools > Place Objects from Scenery XML**, opens an `.xml` file
browser for an MSFS scenery file. Each `SceneryObject` is named by the comment
directly before it:

```xml
<!--SceneryObject name: LOTUS_wasserfilter_001-->
<SceneryObject lat="60.21456851714919" lon="11.09151156430177" alt="0.0" heading="-157.677622" ...>
```

An object of the active collection (including its child collections) with the
same name, for example an empty holding linked collections, is moved to that
position. Other objects stay where they are.

Positions are converted to metres in the local tangent plane of the scene
origin on the WGS84 ellipsoid: +X is east, +Y is north, the origin is (0, 0).
The origin comes from the scene custom properties `lat` and `lon` (decimal
degrees). If the scene has none, enter the origin in the browser sidebar;
**Save Origin in Scene** (on) then writes it to the scene properties, so the
next run uses the same origin.

Options in the browser sidebar:

- **Apply Heading** (on): sets the rotation to the file's heading, clockwise
  from north around Z. Pitch and bank are ignored. Off keeps the rotation.
- **Set Altitude** (off): sets Z to the file's `alt` value in metres. Off keeps
  the current Z. With `altitudeIsAgl="TRUE"`, `alt` is the height above ground.

If a name appears more than once in the file, the first entry moves the
object itself. Each later entry with that name gets a copy of the object with
all its children (for example the LOD collection-instance empties under it),
placed at that entry's position. Copies go into the same collections as their
originals and share their data, so instance empties keep instancing the same
collections (like Alt+D). A copy remembers which entry it belongs to, so
running the operator again moves the existing copies instead of making new
ones. To rebuild the copies, for example after changing the original's
children, delete them and run the operator again.

Parented objects are placed in world space. The summary lists names from the
file that were not found in the active collection, invalid positions, and the
copies made or moved for repeated names.

## Bake emission lightmap

**Object Properties > BleLIZA Object Tools > Emission Lightmap**: choose the
**Target** mesh that holds the lightmap, set the options below it, then click
**Bake Emission Lightmap**. The options are saved with the scene.
Cycles bakes the light that emissive materials in the scene cast onto the
target into the target's UV map (Diffuse bake with Direct and Indirect light).
During the bake the target gets a plain white material, so the lightmap holds
the full light that reaches it, also on parts where its own texture is dark or
black. Unlit areas stay black, so the lightmap can be added to the texture in
the engine. The target's own emission is not part of its lightmap.

Options:

- **Image Name**: empty means `<target>_Lightmap`. An existing image with this
  name is replaced, and materials that already show it switch to the new bake.
- **Resolution**, **UV Map** (empty means the active render UV map) and
  **Margin**.
- **Samples** (64) and **Denoise** (on): the bake is denoised afterwards with
  OpenImageDenoise (the compositor's Denoise node), so 32 to 128 samples are
  usually enough. Bake time grows with samples times pixels.
- **Bounces** (2): how often light may bounce. Fewer is faster; 0 bakes only
  direct light. Glass still lets light through.
- **Use GPU** (on): bakes on the GPU chosen in **Preferences > System > Cycles
  Render Devices**, otherwise on the CPU.
- **Limit to Collections** (empty = whole scene): with one or more collections
  added, only their objects (child collections included) and the target take
  part in the bake; everything else, emitters and lamps included, is left out.
  An empty that instances a chosen collection (for example one made by
  **LOD Collections to Empties**) takes part too, so a linked collection can be
  added directly.
  **Add Collection** starts with the active collection.
- **Light Range** (0 = off): objects whose geometry is farther than this from
  the target, emitters included, are left out of the bake, so Cycles loads less
  of a large scene. A collection instance counts as one object.
- **Emission Only** (on): the world and all lamps are switched off during the
  bake, so only emissive materials light the target. Lamps inside collection
  instances or linked from another file cannot be switched off and still count.
- **Override Lamps** (off), **Lamp Power Mode**, **Lamp Power** (100 W) or
  **Power Factor**, and **Lamp Radius**: every point, spot and area lamp in the
  bake, also inside linked collections and collection instances, is baked as a
  temporary local copy. Mode **Set** gives every copy exactly Lamp Power; mode
  **Multiply** gives it its own power times Power Factor (a 0 W lamp stays
  dark). Copies get Lamp Radius and keep their own spot shape and color; with
  **Override Lamp Color** on they all get **Lamp Color** instead. This works even with Emission
  Only on. Useful when imported lamps have 0 W. Lamps left out by Limit to
  Collections or Light Range, disabled in renders or hidden in the viewport are
  skipped, and sun lamps are not changed. The original lamps add nothing, so
  every lamp shines with exactly the set or multiplied power: a collection instance that holds
  lamps is swapped during the bake for an instance of a local copy of its
  collection without them. Only a linked lamp placed directly in the scene
  (not in a collection instance) keeps its own power; the report says so.
- **Emission Scale**: multiplies the light of emissive materials only; lamps
  are not affected (use Power Factor for those). With Emission Only on, the
  baked light itself is multiplied, which is the same thing and also covers
  materials in linked collections. With Emission Only off, every local
  material's emission strength is multiplied during the bake instead (linked
  materials and strengths driven by node links stay unchanged).
- **32-bit Float (HDR)**: keeps light brighter than 1.0; saved as OpenEXR
  instead of PNG.
- **Save Folder** and **File Name**: where the lightmap is saved, for example
  `//textures/` and `lightmap-bake`. The extension is always `.png`, or `.exr`
  with 32-bit Float, whatever extension is typed. An empty File Name uses the
  image name; an empty Save Folder uses the folder of the `.blend`. With both
  empty the image is packed into the `.blend`. The bake is refused up front if
  the path cannot be used, so no bake time is lost.

Render engine, Cycles settings, world, lamps, objects left out by Light Range,
emission strengths, selection and the active object are restored afterwards,
and the target gets its own materials back. The report and the system console
show the device and the bake time.

## Claude bridge (MCP)

Lets Claude Desktop or Claude Code look into the scene that is open in Blender
and work in it: list collections, objects, LODs, materials and modifiers,
change the selection, run BleLIZA's own tools, and (if you allow it) run Python.

```
Claude Desktop / Claude Code  ──stdio──  mcp_server.py  ──TCP 127.0.0.1:9877──  Blender (BleLIZA add-on)
```

The add-on runs a small socket server that only listens on `127.0.0.1`. Every
command is queued and runs on Blender's main thread, so Blender stays
responsive and nothing touches `bpy` from another thread. `mcp_server.py` ships
inside the add-on folder and needs only the Python standard library, so
Blender's own Python can run it; nothing has to be installed.

### 1. Start the bridge in Blender

Open **3D View > Sidebar (N) > BleLIZA > Claude Bridge** and press **Start
Claude Bridge**. The panel shows the port, connected clients and the last
command. **Edit > Preferences > Add-ons > BleLIZA** has the same settings plus
**Start Bridge with Blender**.

### 2. Connect Claude

The panel's **Desktop Config** and **Code Command** buttons copy a ready-made
config to the clipboard, with the paths of your Blender's Python and of the
installed `mcp_server.py` filled in. Copy it again after updating Blender,
because both paths contain the Blender version.

**Claude Desktop:** open **Settings > Developer > Edit Config** (the file is
`%APPDATA%\Claude\claude_desktop_config.json` on Windows and
`~/Library/Application Support/Claude/claude_desktop_config.json` on macOS),
paste the `bleliza-blender` entry into `mcpServers`, save, and restart Claude
Desktop. On Windows it looks like this:

```json
{
  "mcpServers": {
    "bleliza-blender": {
      "command": "C:\\Program Files\\Blender Foundation\\Blender 3.6\\3.6\\python\\bin\\python.exe",
      "args": [
        "C:\\Users\\<you>\\AppData\\Roaming\\Blender Foundation\\Blender\\3.6\\scripts\\addons\\bleliza_utilities\\mcp_server.py",
        "--port", "9877"
      ]
    }
  }
}
```

**Claude Code:** paste the copied command into a terminal. `--scope user`
makes it available in every project; leave it out to add it to the current
project only:

```
claude mcp add --scope user bleliza-blender -- "C:\Program Files\Blender Foundation\Blender 3.6\3.6\python\bin\python.exe" "C:\Users\<you>\AppData\Roaming\Blender Foundation\Blender\3.6\scripts\addons\bleliza_utilities\mcp_server.py" --port 9877
```

`claude mcp list` shows whether it connected. Any other Python 3.8+ works in
place of Blender's.

### 3. Tools Claude gets

| Tool | What it does |
| --- | --- |
| `get_scene_info` | File, scene, mode, object counts, active object and collection, units, scene custom properties |
| `get_selection` | Selected and active object, active collection |
| `list_collections` | Collection tree with LOD suffix, object counts, exclude/hide state, linked library |
| `lod_report` | Groups `*_LOD<n>` collections by base name with object, vertex and triangle counts; flags missing LOD0, gaps, duplicates, empty LODs and LODs that are not lighter than the previous one |
| `list_objects` | Filter by collection, type, name, regex, LOD, material, selected, visible; paged |
| `get_object` | Transforms, parent, material slots, every modifier setting (incl. Geometry Nodes inputs), custom properties, mesh stats, UV maps |
| `list_materials` / `get_material` | Materials with image textures (path, exists, size), node trees and links |
| `list_images` | Image paths, missing files, packed state |
| `get_viewport_screenshot` | PNG of the 3D Viewport |
| `select_objects`, `set_active_collection` | Change the selection or the active collection |
| `list_bleliza_operators`, `run_bleliza_operator` | Every operator this add-on registers (LOD selection, LOD import, mesh cleanup, material, texture and custom-property tools, and any added later), with their properties |
| `execute_python` | Runs Python in Blender. Off by default |
| `undo` | Undo or redo steps |

Example asks: "Which LOD groups below `ENGM_TaxiSigns` have no LOD2?", "List
materials whose textures are missing on disk", "Select all LOD1 objects under
the active collection", "Set aliza_cast_shadow=1 on every object whose name
contains `fence`".

### Safety

- Only connections from `127.0.0.1` are accepted, and the bridge is off until
  you start it.
- Before every call that changes something (selection, active collection,
  operators, Python) an undo step is pushed, so **Ctrl+Z** or the `undo` tool
  goes back to the state before Claude's change.
- `run_bleliza_operator` only runs this add-on's operators.
- `execute_python` stays refused until you tick **Allow Python Execution** in
  the panel. With **Log Python to Text Editor** (on) every script Claude runs is
  appended to the `BleLIZA Claude Log` text block, so you can read it in the
  Text Editor. Python can do anything your user account can, so turn it on only
  when you need it and save first.
- Operator reports (the messages in Blender's status bar) are not returned,
  only the result status, printed output and what changed in the scene.
