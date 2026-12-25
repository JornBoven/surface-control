"""Saved controller, object, and scene settings."""

import bpy

from .controller_types import CONTROLLER_TYPES
from .controllers.naming import rename_item


# ─────────────────────────────────────────────────────────────────────────────
#  Controller properties
# ─────────────────────────────────────────────────────────────────────────────

class SRF_FREE_Item_Property(bpy.types.PropertyGroup):
    """One controller record in an object's SRF_Free_items collection."""

    # Name and type
    name: bpy.props.StringProperty(name="Name", default="", update=rename_item)
    type: bpy.props.EnumProperty(name="Type", items=CONTROLLER_TYPES)

    # Names of resources belonging to this controller.
    geonode: bpy.props.StringProperty(name="Controller Node")
    vertexgroup: bpy.props.StringProperty(name="Vertex Group")
    bone: bpy.props.StringProperty(name="Control Bone")
    surface_bone: bpy.props.StringProperty(name="Surface Bone")
    armature: bpy.props.PointerProperty(
        name="Armature", type=bpy.types.Object,
        poll=lambda self, obj: obj.type == 'ARMATURE',
    )

    # Validation fills this with an issue identifier; empty means no known issue.
    missing: bpy.props.StringProperty(name="Missing Data")

    # Attachment data
    position_count: bpy.props.IntProperty(name="Position Count", default=0, min=0, max=1)
    position_1: bpy.props.FloatVectorProperty(name="Position", size=3, subtype='TRANSLATION')
    index_1: bpy.props.IntVectorProperty(name="Triangle Indices", size=3, min=0)
    weights_1: bpy.props.FloatVectorProperty(name="Barycentric Weights", size=3)

    # Placement settings
    radius: bpy.props.FloatProperty(name="Radius", default=0.0, min=0.0, subtype='DISTANCE')
    twist: bpy.props.FloatProperty(name="Twist", default=0.0, subtype='ANGLE')


# ─────────────────────────────────────────────────────────────────────────────
#  Object properties
# ─────────────────────────────────────────────────────────────────────────────

class SRF_FREE_Object_Property(bpy.types.PropertyGroup):
    """Name of the modifier node tree owned by this object."""

    nodegroup: bpy.props.StringProperty(name="Controller Node Group")


# ─────────────────────────────────────────────────────────────────────────────
#  Scene properties
# ─────────────────────────────────────────────────────────────────────────────

class SRF_FREE_Scene_Property(bpy.types.PropertyGroup):
    """Weight defaults and the armature used by newly created controllers."""

    weight_mode: bpy.props.EnumProperty(
        name="Weight Mode",
        description="How distance is measured when creating or rebuilding weights",
        items=(
            ('SURFACE', "Surface", "Measure distance along the connected mesh surface"),
            ('VOLUME', "Volume", "Measure straight-line distance, including disconnected mesh parts"),
        ),
        default='SURFACE',
    )
    # poll filters the objects shown by the armature picker.
    armature: bpy.props.PointerProperty(
        name="Armature",
        description="Armature used for newly created control bones",
        type=bpy.types.Object,
        poll=lambda self, obj: obj.type == 'ARMATURE' and obj.name in bpy.context.view_layer.objects,
    )
