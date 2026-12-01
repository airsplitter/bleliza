"""Batch cleanup for many .blend files: merge by distance, reset vectors and
clear custom normals on every mesh, without opening Blender's UI.

Does the same as BleLIZA's "Merge by Distance & Reset Vectors" (which now
ends with "Clear Custom Normals"), for whole folders of .blend files.
Needs only Blender 3.6 (or 4.x); the add-on does not have to be installed.

Usage (Windows, see batch_clean_normals.bat for a ready-made launcher):

    blender.exe -b --factory-startup --python batch_clean_normals.py -- ^
        --input "D:\\scenes" --output "D:\\scenes_clean" [options]

Options (after the lone "--"):
    --input DIR       Folder with the .blend files (required).
    --output DIR      Write cleaned copies here, same sub folder layout.
                      The originals are not touched (recommended).
    --in-place        Overwrite the originals instead of --output. Blender
                      keeps the previous version as "<name>.blend1".
    --dry-run         Open and analyse every file, save nothing. The report
                      shows what would change.
    --recursive       Also process .blend files in sub folders.
    --merge-distance  Merge distance in meters (default 0.0001).
    --no-merge        Only clear custom normals, skip merge by distance.
    --overwrite       With --output: redo files that already exist there.
                      Without it, already written files are skipped, so a
                      stopped run can simply be started again.
    --report FILE     CSV report path (default: batch_clean_report_<time>.csv
                      in the output folder, or the input folder).

Per file and per mesh, exactly like the add-on:
- Only local meshes used by at least one object are processed; meshes
  linked from libraries are skipped. Shared mesh data is processed once.
- Merge by distance works on visible geometry (hidden vertices stay as they
  are) and respects the scene's unit scale, like typing 0.0001 m into
  Blender's Merge by Distance field.
- Reset Vectors + Clear Custom Normals: the custom split normals layer is
  removed, so shading falls back to the default normals (with the mesh's
  smooth/flat and auto smooth settings), and the file gets smaller.
- Startup scripts in the files are not run (--factory-startup and Blender's
  default "Auto Run Python Scripts" off). Compression of each file is kept.
"""
import argparse
import csv
import os
import sys
import time
import traceback
from pathlib import Path

import bpy
import bmesh  # After bpy, so it also works with bpy as a Python module.

REPORT_FIELDS = (
    "file", "status", "meshes", "meshes_with_custom_normals",
    "custom_normals_cleared", "vertices_merged", "size_before_kb",
    "size_after_kb", "saved_kb", "seconds", "message",
)


def parse_args(argv):
    argv = argv[argv.index("--") + 1:] if "--" in argv else []
    parser = argparse.ArgumentParser(
        prog="blender -b --factory-startup --python batch_clean_normals.py --",
        description="Merge by distance, reset vectors and clear custom normals "
                    "in many .blend files.")
    parser.add_argument("--input", required=True, type=Path)
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--output", type=Path)
    target.add_argument("--in-place", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--recursive", action="store_true")
    parser.add_argument("--merge-distance", type=float, default=0.0001)
    parser.add_argument("--no-merge", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(argv)
    if not args.dry_run and not args.output and not args.in_place:
        parser.error("choose --output DIR, --in-place or --dry-run")
    if not args.input.is_dir():
        parser.error(f"input folder not found: {args.input}")
    if args.output and args.output.resolve() == args.input.resolve():
        parser.error("--output must differ from --input (or use --in-place)")
    return args


def find_blend_files(folder, recursive, skip=None):
    pattern = "**/*.blend" if recursive else "*.blend"
    files = []
    for path in sorted(folder.glob(pattern)):
        # Don't pick up our own output when it lives inside the input folder.
        if skip and skip.resolve() in path.resolve().parents:
            continue
        if path.is_file():
            files.append(path)
    return files


def merge_threshold(scene, distance):
    """Same value as typing `distance` m in Merge by Distance."""
    units = scene.unit_settings
    return distance / (units.scale_length if units.system != 'NONE' else 1.0)


def scene_for_mesh(mesh, user_objects):
    """Scene whose unit settings apply to the mesh (first scene that uses it)."""
    for scene in bpy.data.scenes:
        if any(obj.name in scene.objects for obj in user_objects):
            return scene
    return bpy.context.scene


def clean_mesh(mesh, threshold, merge, dry_run):
    """Return (vertices merged, had custom normals)."""
    had_custom = mesh.has_custom_normals
    merged = 0
    if merge and mesh.vertices:
        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            before = len(bm.verts)
            verts = [v for v in bm.verts if not v.hide]
            bmesh.ops.remove_doubles(bm, verts=verts, dist=threshold)
            merged = before - len(bm.verts)
            if merged and not dry_run:
                bm.to_mesh(mesh)
        finally:
            bm.free()
    if had_custom and not dry_run:
        clear_custom_normals(mesh)
    return merged, had_custom


def clear_custom_normals(mesh):
    """Remove the custom split normals layer (Blender 3.6 and 4.x)."""
    # Blender 3.6 has no data API for this; its own operator needs a mesh
    # object in context. A temporary object keeps the scenes untouched.
    temp = bpy.data.objects.new("__bleliza_clear_normals__", mesh)
    try:
        with bpy.context.temp_override(object=temp, active_object=temp):
            bpy.ops.mesh.customdata_custom_splitnormals_clear()
    finally:
        bpy.data.objects.remove(temp)
    if mesh.has_custom_normals:
        raise RuntimeError(f"could not clear custom normals on {mesh.name}")


def process_file(path, destination, args):
    row = {"file": str(path), "size_before_kb": round(path.stat().st_size / 1024)}
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False)

    users = {}
    for obj in bpy.data.objects:
        if obj.type == 'MESH' and obj.data is not None:
            users.setdefault(obj.data, []).append(obj)
    meshes = [m for m in users if m.library is None]

    merged_total = with_custom = cleared = 0
    for mesh in meshes:
        threshold = merge_threshold(scene_for_mesh(mesh, users[mesh]),
                                    args.merge_distance)
        merged, had_custom = clean_mesh(mesh, threshold, not args.no_merge,
                                        args.dry_run)
        merged_total += merged
        with_custom += had_custom
        cleared += had_custom and not args.dry_run

    row.update(meshes=len(meshes), meshes_with_custom_normals=with_custom,
               custom_normals_cleared=cleared, vertices_merged=merged_total)
    if args.dry_run:
        row["status"] = "dry-run"
        return row

    destination.parent.mkdir(parents=True, exist_ok=True)
    # No "compress" argument: Blender keeps each file's own compression.
    bpy.ops.wm.save_as_mainfile(filepath=str(destination), copy=False)
    row["size_after_kb"] = round(destination.stat().st_size / 1024)
    row["saved_kb"] = row["size_before_kb"] - row["size_after_kb"]
    row["status"] = "saved"
    return row


def main():
    args = parse_args(sys.argv)
    # Keep "<name>.blend1" as backup when overwriting in place.
    bpy.context.preferences.filepaths.save_version = max(
        1, bpy.context.preferences.filepaths.save_version)

    files = find_blend_files(args.input, args.recursive, skip=args.output)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    report = args.report or ((args.output or args.input)
                             / f"batch_clean_report_{stamp}.csv")
    report.parent.mkdir(parents=True, exist_ok=True)
    mode = "DRY RUN" if args.dry_run else ("in place" if args.in_place else
                                           f"to {args.output}")
    print(f"[BleLIZA Batch] {len(files)} .blend file(s), {mode}. Report: {report}")

    totals = {"saved": 0, "skipped": 0, "dry-run": 0, "error": 0}
    before_kb = after_kb = 0
    with open(report, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=REPORT_FIELDS)
        writer.writeheader()
        for number, path in enumerate(files, 1):
            destination = (path if args.in_place or args.dry_run
                           else args.output / path.relative_to(args.input))
            start = time.time()
            if (args.output and not args.dry_run and not args.overwrite
                    and destination.exists()):
                row = {"file": str(path), "status": "skipped",
                       "message": "already in output folder"}
            else:
                try:
                    row = process_file(path, destination, args)
                except Exception as exc:  # Keep going with the other files.
                    traceback.print_exc()
                    row = {"file": str(path), "status": "error",
                           "message": f"{type(exc).__name__}: {exc}"}
            row["seconds"] = round(time.time() - start, 1)
            writer.writerow(row)
            handle.flush()
            totals[row["status"]] += 1
            if row["status"] == "saved":
                before_kb += row["size_before_kb"]
                after_kb += row["size_after_kb"]
            print(f"[BleLIZA Batch] {number}/{len(files)} {row['status']}: "
                  f"{path.name} - custom normals on "
                  f"{row.get('meshes_with_custom_normals', '-')} of "
                  f"{row.get('meshes', '-')} mesh(es), "
                  f"{row.get('vertices_merged', '-')} vertices merged"
                  + (f", {row['size_before_kb']} -> {row['size_after_kb']} KB"
                     if row["status"] == "saved" else "")
                  + (f" ({row['message']})" if row.get("message") else ""))

    print(f"[BleLIZA Batch] Done: {totals['saved']} saved, {totals['skipped']} "
          f"skipped, {totals['dry-run']} analysed, {totals['error']} error(s). "
          f"Size {before_kb / 1024:.1f} MB -> {after_kb / 1024:.1f} MB. "
          f"Report: {report}")
    return 1 if totals["error"] else 0


if __name__ == "__main__":
    code = main()
    if bpy.app.background:
        sys.exit(code)
