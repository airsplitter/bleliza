"""Run with Blender 3.6 or 4.x:
blender --background --factory-startup --python tests/test_batch_clean_normals.py
"""
import csv
import subprocess
import sys
import tempfile
from pathlib import Path

import bpy

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "batch_clean_normals.py"


def make_mesh(name, near=0.00005):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0), (near, 0, 0)], [], [(0, 1, 2)])
    if hasattr(mesh, "use_auto_smooth"):
        mesh.use_auto_smooth = True
    mesh.polygons[0].use_smooth = True
    mesh.normals_split_custom_set([(1, 0, 0)] * len(mesh.loops))
    return mesh


def make_file(path, objects):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    shared = None
    for i in range(objects):
        mesh = shared if (i == 1 and shared) else make_mesh(f"M{i}")
        shared = shared or mesh
        obj = bpy.data.objects.new(f"O{i}", mesh)
        bpy.context.scene.collection.objects.link(obj)
    path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(path))


def run(*args):
    if "bpy" in sys.modules and not Path(sys.executable).stem.startswith("blender"):
        cmd = [sys.executable, str(SCRIPT), "--", *args]  # bpy as a module
    else:
        cmd = [bpy.app.binary_path, "-b", "--factory-startup", "--python",
               str(SCRIPT), "--", *args]
    return subprocess.run(cmd, capture_output=True, text=True)


def read_report(path):
    with open(path, newline="", encoding="utf-8") as handle:
        return {Path(r["file"]).name: r for r in csv.DictReader(handle)}


def inspect(path):
    bpy.ops.wm.open_mainfile(filepath=str(path))
    return {m.name: (len(m.vertices), m.has_custom_normals) for m in bpy.data.meshes}


root = Path(tempfile.mkdtemp())
src, out = root / "in", root / "out"
make_file(src / "a.blend", 3)
make_file(src / "sub" / "b.blend", 1)

# Dry run saves nothing.
result = run("--input", str(src), "--dry-run", "--recursive",
             "--report", str(root / "dry.csv"))
assert result.returncode == 0, result.stdout + result.stderr
rows = read_report(root / "dry.csv")
assert rows["a.blend"]["status"] == "dry-run"
assert rows["a.blend"]["meshes"] == "2"  # O0/O1 share M0.
assert rows["a.blend"]["meshes_with_custom_normals"] == "2"
assert rows["a.blend"]["vertices_merged"] == "2"
assert not out.exists()
assert inspect(src / "a.blend")["M0"] == (4, True)
print("PASS: dry run reports and saves nothing")

# Output folder: cleaned copies, originals untouched, sub folders kept.
result = run("--input", str(src), "--output", str(out), "--recursive")
assert result.returncode == 0, result.stdout + result.stderr
assert inspect(out / "a.blend") == {"M0": (3, False), "M2": (3, False)}
assert inspect(out / "sub" / "b.blend") == {"M0": (3, False)}
assert inspect(src / "a.blend")["M0"] == (4, True)
report = next(out.glob("batch_clean_report_*.csv"))
rows = read_report(report)
assert rows["a.blend"]["status"] == "saved" and rows["a.blend"]["custom_normals_cleared"] == "2"
print("PASS: cleaned copies written, originals untouched")

# Second run resumes: existing outputs are skipped.
result = run("--input", str(src), "--output", str(out), "--recursive",
             "--report", str(root / "again.csv"))
assert result.returncode == 0
assert {r["status"] for r in read_report(root / "again.csv").values()} == {"skipped"}
print("PASS: rerun skips finished files")

# In place keeps a .blend1 backup; a broken file is reported, not fatal.
(src / "broken.blend").write_bytes(b"not a blend file")
result = run("--input", str(src), "--in-place", "--report", str(root / "inplace.csv"))
assert result.returncode == 1
rows = read_report(root / "inplace.csv")
assert rows["broken.blend"]["status"] == "error"
assert rows["a.blend"]["status"] == "saved"
assert (src / "a.blend1").exists()
assert inspect(src / "a.blend")["M0"] == (3, False)
assert inspect(src / "a.blend1")["M0"] == (4, True)
print("PASS: in place with .blend1 backup, errors reported and run continues")
