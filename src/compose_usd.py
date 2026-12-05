import glob
import os

import numpy
from PIL import Image
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

# ---- Settings ----

# Paths are relative to the repository root, where every command runs
usd_directory = "output/usd"
palette_path = "output/usd/palette.usda"
palette_directory = "output/usd/palette"   # the palette's textures
root_path = "output/usd/backrooms.usda"

# One color per material of the Blender project (sRGB, 0-255)
material_colors = {"Carpet": (58, 123, 213), "Plaster": (232, 197, 71), "Trim": (224, 112, 58),
                    "Concrete": (142, 108, 196), "Ceiling": (93, 187, 99), "LightFrame": (208, 208, 208),
                    "Light": (255, 255, 255)}
border_color = (26, 26, 26)
border_metres = 0.015       # border width on every face...
maximum_border_share = 0.25     # ...but at most a quarter of the face, so the smallest faces keep some color
texture_pixels = 512        # each class's texture is a 512 x 512 square, stretched over its faces
meshes = ["Floor/floor_points", "Ceiling/ceiling_points", "Walls/walls_points",
          "Pillars/pillars_points", "Lights/lights_points"]


def class_name(material, width_centimetres, height_centimetres):
    """Palette material for one material at one face size, e.g. id_Trim_200x15."""
    return f"id_{material}_{width_centimetres}x{height_centimetres}"


# ---- Faces: material and size ----

def bound_name(primitive):
    """Name of the material a prim is directly bound to in Blender's export."""
    targets = UsdShade.MaterialBindingAPI(primitive).GetDirectBindingRel().GetTargets()
    return targets[0].name if targets else None


def subsets(mesh_primitive):
    """The material subsets Blender exported under a mesh."""
    return [child for child in mesh_primitive.GetChildren() if child.GetTypeName() == "GeomSubset"]


def face_classes(mesh_primitive):
    """Per face of an exported mesh: its material and its size in cm (all faces are rectangles).

    The size is measured along the face's first edge (u) and second edge (v), the directions the
    0-1 texture square is laid along.
    """
    mesh = UsdGeom.Mesh(mesh_primitive)
    positions = numpy.array(mesh.GetPointsAttr().Get())
    corners = numpy.array(mesh.GetFaceVertexIndicesAttr().Get()).reshape(-1, 4)
    width = numpy.linalg.norm(positions[corners[:, 1]] - positions[corners[:, 0]], axis=1)
    height = numpy.linalg.norm(positions[corners[:, 2]] - positions[corners[:, 1]], axis=1)
    # The material: the mesh's own binding, unless a material subset covers the face
    material = numpy.full(len(corners), bound_name(mesh_primitive), dtype=object)
    for subset in subsets(mesh_primitive):
        material[numpy.array(subset.GetAttribute("indices").Get())] = bound_name(subset)
    return [(face_material, int(face_width), int(face_height)) for face_material, face_width, face_height in zip(material, numpy.round(width * 100), numpy.round(height * 100))]


def all_classes():
    """Every (material, width, height) in every exported map, so one palette serves them all."""
    found = set()
    for interior_path in glob.glob(f"{usd_directory}/*/interior.usdc"):
        stage = Usd.Stage.Open(interior_path)
        for mesh_path in meshes:
            primitive = stage.GetPrimAtPath(f"/root/{mesh_path}")
            if primitive.IsValid():
                found.update(face_classes(primitive))
    return sorted(found)


# ---- Palette (one shared layer) ----

def border_pixels(size_centimetres):
    """Border width in texture pixels across a face side of this length."""
    size = size_centimetres / 100
    return max(1, round(min(border_metres, maximum_border_share * size) / size * texture_pixels))


def border_texture(color, width_centimetres, height_centimetres):
    """The color with a dark frame that comes out border_metres wide on a face of this size."""
    pixels = numpy.full((texture_pixels, texture_pixels, 3), color, dtype=numpy.uint8)
    across_u, across_v = border_pixels(width_centimetres), border_pixels(height_centimetres)
    pixels[:, :across_u] = border_color
    pixels[:, -across_u:] = border_color
    pixels[:across_v, :] = border_color
    pixels[-across_v:, :] = border_color
    return Image.fromarray(pixels)


def write_palette(classes):
    """A bordered color texture per class, and a UsdPreviewSurface material that shows it."""
    os.makedirs(palette_directory, exist_ok=True)
    for old in glob.glob(f"{palette_directory}/id_*.png"):
        os.remove(old)   # textures of an earlier palette
    stage = Usd.Stage.CreateNew(palette_path)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    stage.SetDefaultPrim(stage.DefinePrim("/Palette", "Scope"))
    for material_name, width_centimetres, height_centimetres in classes:
        name = class_name(material_name, width_centimetres, height_centimetres)
        border_texture(material_colors[material_name], width_centimetres, height_centimetres).save(f"{palette_directory}/{name}.png")

        material = UsdShade.Material.Define(stage, f"/Palette/{name}")
        reader = UsdShade.Shader.Define(stage, f"/Palette/{name}/TextureCoordinates")
        reader.CreateIdAttr("UsdPrimvarReader_float2")
        reader.CreateInput("varname", Sdf.ValueTypeNames.String).Set("st")   # a string in USD 0.24
        texture = UsdShade.Shader.Define(stage, f"/Palette/{name}/Texture")
        texture.CreateIdAttr("UsdUVTexture")
        texture.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(f"./palette/{name}.png")
        texture.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(reader.ConnectableAPI(), "result")
        texture.CreateOutput("rgb", Sdf.ValueTypeNames.Float3)
        surface = UsdShade.Shader.Define(stage, f"/Palette/{name}/Surface")
        surface.CreateIdAttr("UsdPreviewSurface")
        surface.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(texture.ConnectableAPI(), "rgb")
        surface.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(texture.ConnectableAPI(), "rgb")
        surface.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.9)
        material.CreateSurfaceOutput().ConnectToSource(surface.ConnectableAPI(), "surface")
    stage.GetRootLayer().Save()


# ---- Material view (one overlay layer per map) ----

def write_material_view(tag):
    """materials_view.usdc: overrides under /Interior, one 0-1 texture square per face, subsets by
    material and size."""
    source = Usd.Stage.Open(f"{usd_directory}/{tag}/interior.usdc")
    view = Usd.Stage.CreateNew(f"{usd_directory}/{tag}/materials_view.usdc")
    root = view.OverridePrim("/Interior")
    view.SetDefaultPrim(root)
    # The shared palette, referenced inside this layer so the bindings stay within /Interior
    view.DefinePrim("/Interior/Palette", "Scope").GetReferences().AddReference("../palette.usda")
    counts = {}
    for mesh_path in meshes:
        mesh_primitive = source.GetPrimAtPath(f"/root/{mesh_path}")
        if not mesh_primitive.IsValid():
            continue   # e.g. DFS maps have no pillars
        classes = face_classes(mesh_primitive)
        target = view.OverridePrim(f"/Interior/{mesh_path}")
        # Every face gets the whole texture, laid along its first and second edge
        unit_square = [Gf.Vec2f(0, 0), Gf.Vec2f(1, 0), Gf.Vec2f(1, 1), Gf.Vec2f(0, 1)] * len(classes)
        UsdGeom.PrimvarsAPI(target).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray,
                                                  UsdGeom.Tokens.faceVarying).Set(Vt.Vec2fArray(unit_square))
        # Blender's material subsets are switched off here (not deleted) and replaced by one
        # subset per material and face size
        for subset in subsets(mesh_primitive):
            view.OverridePrim(f"/Interior/{mesh_path}/{subset.GetName()}").SetActive(False)
        by_class = {}
        for face, face_class in enumerate(classes):
            by_class.setdefault(face_class, []).append(face)
        for face_class, faces in sorted(by_class.items()):
            name = class_name(*face_class)
            subset = UsdGeom.Subset.Define(view, f"/Interior/{mesh_path}/{name}")
            subset.CreateElementTypeAttr(UsdGeom.Tokens.face)
            subset.CreateFamilyNameAttr("materialBind")
            subset.CreateIndicesAttr(Vt.IntArray(faces))
            UsdShade.MaterialBindingAPI.Apply(subset.GetPrim()).Bind(
                UsdShade.Material(view.GetPrimAtPath(f"/Interior/Palette/{name}")))
            counts[name] = len(faces)
        # Also re-bind the mesh itself, to its largest class: Unity's importer ignores a subset that
        # covers the whole mesh (floor and ceiling have one size only) and uses the mesh's binding
        largest = class_name(*max(by_class, key=lambda face_class: len(by_class[face_class])))
        UsdShade.MaterialBindingAPI.Apply(target).Bind(UsdShade.Material(view.GetPrimAtPath(f"/Interior/Palette/{largest}")))
    view.GetRootLayer().Save()
    return counts


# ---- Map stage ----

def write_map(tag):
    """map.usda: Blender's export, alone or under the material view, chosen by a variant set."""
    stage = Usd.Stage.CreateNew(f"{usd_directory}/{tag}/map.usda")
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    root = UsdGeom.Xform.Define(stage, "/Map").GetPrim()
    stage.SetDefaultPrim(root)
    root.SetCustomDataByKey("map", tag)
    interior = stage.DefinePrim("/Map/Interior", "Xform")
    variants = interior.GetVariantSets().AddVariantSet("display")
    for name, layers in (("textured", [("./interior.usdc", None)]),
                         ("materials", [("./materials_view.usdc", "/Interior"), ("./interior.usdc", None)])):
        variants.AddVariant(name)
        variants.SetVariantSelection(name)
        with variants.GetVariantEditContext():
            for asset, primitive_path in layers:
                if primitive_path:
                    interior.GetReferences().AddReference(asset, primitive_path, position=Usd.ListPositionBackOfPrependList)
                else:
                    interior.GetReferences().AddReference(asset, position=Usd.ListPositionBackOfPrependList)
    variants.SetVariantSelection("textured")
    stage.GetRootLayer().Save()


# ---- Root stage ----

def write_root(tags, default_tag):
    """backrooms.usda: one prim whose "map" variant set loads each map as a payload."""
    stage = Usd.Stage.CreateNew(root_path)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    root = UsdGeom.Xform.Define(stage, "/Backrooms").GetPrim()
    stage.SetDefaultPrim(root)
    variants = root.GetVariantSets().AddVariantSet("map")
    for tag in tags:
        variants.AddVariant(tag)
        variants.SetVariantSelection(tag)
        with variants.GetVariantEditContext():
            stage.DefinePrim("/Backrooms/Map").GetPayloads().AddPayload(f"./{tag}/map.usda")
    variants.SetVariantSelection(default_tag)
    stage.GetRootLayer().Save()


# ---- Main ----

def main():
    # Every map that has been exported
    tags = sorted(tag for tag in os.listdir(usd_directory)
                  if os.path.exists(f"{usd_directory}/{tag}/interior.usdc"))
    classes = all_classes()
    write_palette(classes)
    print(f"palette: {len(classes)} classes (material x face size)")
    for tag in tags:
        counts = write_material_view(tag)
        write_map(tag)
        print(f"{tag}: {len(counts)} subsets, {sum(counts.values())} faces", flush=True)
    write_root(tags, "markov_121_101" if "markov_121_101" in tags else tags[0])
    print("wrote", root_path)


if __name__ == "__main__":
    main()
