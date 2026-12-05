import json
import math
import os

import bpy
from bpy_extras.io_utils import ImportHelper

# Global Variables

kinds = ["floor", "ceiling", "walls", "pillars", "lights"]


# Functions

def source_name(name):
    """Name of the point-cloud object for a kind: "walls" -> "Wall points"."""
    return name.rstrip("s").capitalize() + " points"


def usd_path_for(points_path):
    """Where a map's USD goes: usd/<map>/interior.usdc next to its points file."""
    map_name = os.path.splitext(os.path.basename(points_path))[0]
    return os.path.join(os.path.dirname(points_path), "usd", map_name, "interior.usdc")


def fill_points(mesh, name, point_list):
    """Replace a mesh's vertices with one vertex per point, each with an 'angle' attribute."""
    mesh.clear_geometry()
    mesh.from_pydata([(point[0], point[1], 0) for point in point_list], [], [])
    # Walls carry their facing in degrees as the third value. Everything else is unrotated.
    angles = [math.radians(point[2]) if name == "walls" else 0.0 for point in point_list]
    attribute = mesh.attributes.get("angle") or mesh.attributes.new("angle", "FLOAT", "POINT")
    if angles:
        attribute.data.foreach_set("value", angles)
    mesh.update()


def load_points_file(path):
    """Refill every point-cloud object from a points file. Returns the number of points."""
    points = json.load(open(path))
    if not all(name in points for name in kinds):
        raise ValueError("this is not a points file from generate_maps.py")
    for name in kinds:
        fill_points(bpy.data.objects[source_name(name)].data, name, points[name])
    # Remember the file so the export knows the map's name
    bpy.context.scene["points_file"] = path
    return sum(len(points[name]) for name in kinds)


def export_usd(path):
    """Copy each kind's Geometry Nodes result into a real mesh and export those as OpenUSD."""
    scene = bpy.context.scene
    dependency_graph = bpy.context.evaluated_depsgraph_get()
    was_selected = list(bpy.context.selected_objects)
    for item in was_selected:
        item.select_set(False)

    baked_objects = []
    for name in kinds:
        source = bpy.data.objects[source_name(name)]

        # Kinds with no points are left out (DFS mazes have no pillars)
        if not source.data.vertices:
            continue

        # The exporter needs real meshes with material slots, so copy the result out of the graph
        mesh = bpy.data.meshes.new_from_object(source.evaluated_get(dependency_graph))
        mesh.name = name + "_points"

        baked_object = bpy.data.objects.new(name.capitalize(), mesh)
        scene.collection.objects.link(baked_object)
        baked_object.select_set(True)
        baked_objects.append(baked_object)

    # Only the baked copies are selected, so only they are exported
    os.makedirs(os.path.dirname(path), exist_ok=True)
    bpy.ops.wm.usd_export(
        filepath=path, selected_objects_only=True, visible_objects_only=False,
        convert_orientation=True, export_global_forward_selection="NEGATIVE_Z",
        export_global_up_selection="Y", evaluation_mode="RENDER",
        overwrite_textures=True)

    # Remove the copies again so the scene keeps its live Geometry Nodes
    for baked_object in baked_objects:
        mesh = baked_object.data
        bpy.data.objects.remove(baked_object)
        bpy.data.meshes.remove(mesh)
    for item in was_selected:
        item.select_set(True)


# Classes

class LoadPointsOperator(bpy.types.Operator, ImportHelper):
    """Load a points file made by generate_maps.py and rebuild the map"""
    bl_idname = "backrooms.load_points"
    bl_label = "Load Points File"
    filename_ext = ".json"
    filter_glob: bpy.props.StringProperty(default="*.json", options={"HIDDEN"})

    def execute(self, context):
        # A wrong file is reported in Blender's status bar and changes nothing
        try:
            count = load_points_file(self.filepath)
        except (ValueError, KeyError, json.JSONDecodeError) as problem:
            self.report({"ERROR"}, f"Could not load {self.filepath}: {problem}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Built {count} points from {self.filepath}")
        return {"FINISHED"}


class ExportUSDOperator(bpy.types.Operator):
    """Export the built map as OpenUSD, to usd/<map>/interior.usdc next to its points file"""
    bl_idname = "backrooms.export_usd"
    bl_label = "Export USD"

    def execute(self, context):
        points_path = context.scene.get("points_file", "")
        if not points_path:
            self.report({"ERROR"}, "Load a points file first")
            return {"CANCELLED"}
        usd_path = usd_path_for(points_path)
        export_usd(usd_path)
        self.report({"INFO"}, f"Exported {usd_path}")
        return {"FINISHED"}


class BackroomsPanel(bpy.types.Panel):
    """Sidebar tab holding the two buttons"""
    bl_idname = "BACKROOMS_PT_panel"
    bl_label = "Backrooms"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Backrooms"

    def draw(self, context):
        # Show which map is loaded, then the two steps in order
        points_path = context.scene.get("points_file", "")
        self.layout.label(text="Map: " + (os.path.basename(points_path) or "none loaded"))
        self.layout.operator("backrooms.load_points")
        self.layout.operator("backrooms.export_usd")


def registered_name(blender_class):
    """The name Blender lists a class under in bpy.types once it is registered."""
    if issubclass(blender_class, bpy.types.Operator):
        prefix, name = blender_class.bl_idname.split(".")
        return f"{prefix.upper()}_OT_{name}"
    return blender_class.bl_idname


def register():
    """Add the buttons to Blender (safe to run more than once)."""
    for blender_class in (LoadPointsOperator, ExportUSDOperator, BackroomsPanel):
        old_class = getattr(bpy.types, registered_name(blender_class), None)
        if old_class:
            bpy.utils.unregister_class(old_class)
        bpy.utils.register_class(blender_class)


if __name__ == "__main__":
    register()
