import os
import sys

from pxr import Gf, Usd, UsdGeom, UsdShade, UsdUtils


# Global Variables

root_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "output", "usd", "backrooms.usda")
unit_square = [Gf.Vec2f(0, 0), Gf.Vec2f(1, 0), Gf.Vec2f(1, 1), Gf.Vec2f(0, 1)]
problems = []


# Functions

def bound_material(primitive):
    """Name of the material a prim is bound to (after composition)."""
    material, _ = UsdShade.MaterialBindingAPI(primitive).ComputeBoundMaterial()
    return material.GetPrim().GetName() if material else None


def face_materials(mesh_primitive):
    """Material of every face after composition: the active subsets' bindings, else the mesh's."""
    faces = len(UsdGeom.Mesh(mesh_primitive).GetFaceVertexCountsAttr().Get())
    names = [bound_material(mesh_primitive)] * faces
    seen = [0] * faces
    for subset in UsdGeom.Subset.GetAllGeomSubsets(UsdGeom.Imageable(mesh_primitive)):   # active ones only
        name = bound_material(subset.GetPrim())
        for face in subset.GetIndicesAttr().Get():
            names[face] = name
            seen[face] += 1
    return names, seen


def check_meshes(stage, display, originals):
    """Compare every mesh with what the display should show; return a list of faults."""
    faults = []
    for primitive in stage.Traverse():
        if not primitive.IsA(UsdGeom.Mesh):
            continue
        key = primitive.GetName()
        names, seen = face_materials(primitive)
        if display == "textured":
            originals[key] = names
            continue
        # Material view: one 0-1 texture square per face...
        texture_coordinates = UsdGeom.PrimvarsAPI(primitive).GetPrimvar("st").ComputeFlattened()
        squares = [list(texture_coordinates[index:index + 4]) for index in range(0, len(texture_coordinates), 4)]
        if len(texture_coordinates) != 4 * len(names) or any(square != unit_square for square in squares):
            faults.append(f"{key}: texture coordinates")
        # ...every face in exactly one subset, colored for the material it had
        if any(count != 1 for count in seen):
            faults.append(f"{key}: {sum(count != 1 for count in seen)} faces not in exactly one subset")
        wrong = sum(not (name or "").startswith(f"id_{original}_") for name, original in zip(names, originals[key]))
        if wrong:
            faults.append(f"{key}: {wrong} faces in the wrong color")
        # The mesh's own binding must be a material-view color too (Unity uses it when a mesh has
        # a single subset covering every face)
        if not (bound_material(primitive) or "").startswith("id_"):
            faults.append(f"{key}: mesh still bound to {bound_material(primitive)}")
    return faults


# Main Code

diagnostics = UsdUtils.CoalescingDiagnosticDelegate()
stage = Usd.Stage.Open(root_path, Usd.Stage.LoadAll)
map_variants = stage.GetPrimAtPath("/Backrooms").GetVariantSet("map")
for tag in map_variants.GetVariantNames():
    map_variants.SetVariantSelection(tag)   # in memory only: the file is not saved
    display = stage.GetPrimAtPath("/Backrooms/Map/Interior").GetVariantSet("display")
    originals = {}   # material of every mesh and subset in the textured display
    for name in ("textured", "materials"):
        # USD composes the newly selected variant here, so any composition errors are reported now
        display.SetVariantSelection(name)
        errors = [diagnostic.commentary for diagnostic in diagnostics.TakeUncoalescedDiagnostics()]
        faults = check_meshes(stage, name, originals)
        if errors or faults:
            problems.append((tag, name, errors[:3], faults[:3]))
        bindings = sorted(set(material_name for names in originals.values() for material_name in names if material_name)) if name == "textured" else ""
        print(f"{tag:15s} {name:9s} composition errors {len(errors)}  faults {len(faults)}  "
              f"{'materials ' + ', '.join(bindings) if bindings else ''}  {'OK' if not errors and not faults else 'PROBLEM'}",
              flush=True)
        for fault in faults[:3]:
            print("    ", fault)
    display.SetVariantSelection("textured")

# USD's own checks on the layers and the files they reference
checker = UsdUtils.ComplianceChecker(rootPackageOnly=False, skipVariants=False)
checker.CheckCompliance(root_path)
for kind, messages in (("error", checker.GetErrors()), ("failed check", checker.GetFailedChecks())):
    for message in messages:
        print(f"compliance {kind}: {message}")
        problems.append(("compliance", kind, [message], []))
print(f"compliance warnings: {len(checker.GetWarnings())}")
for message in checker.GetWarnings()[:5]:
    print("  ", message)
print("RESULT:", "clean" if not problems else f"{len(problems)} problem(s)")
sys.exit(1 if problems else 0)
