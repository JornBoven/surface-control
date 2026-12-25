"""Load the controller node groups bundled with Surface Control."""

from pathlib import Path

import bpy

# ─────────────────────────────────────────────────────────────────────────────
#  Constants
# ─────────────────────────────────────────────────────────────────────────────

NODE_GROUP_LIBRARY_PATH = (
    Path(__file__).resolve().parents[1] / "assets" / "node_groups" / "node_groups.blend"
)

# The controller definition and the group nested inside it.
CONTROL_GROUP_NAME = 'SRF_Control'
NODE_GROUP_NAMES = (CONTROL_GROUP_NAME, 'SRF_Surface_Transform')


# ─────────────────────────────────────────────────────────────────────────────
#  Load bundled node groups
# ─────────────────────────────────────────────────────────────────────────────

def ensure_node_groups():
    """Append the controller definition if needed and return it.

    An existing SRF_Control group is reused by name, preserving any user edits.
    Otherwise SRF_Control and its nested group are appended from the library.
    """
    group = bpy.data.node_groups.get(CONTROL_GROUP_NAME)
    if group is not None:
        if group.bl_idname != 'GeometryNodeTree':
            raise ValueError(f"{CONTROL_GROUP_NAME} must be a Geometry Nodes group")
        return group

    library_path = NODE_GROUP_LIBRARY_PATH
    if not library_path.is_file():
        raise FileNotFoundError(f"Surface Control node library not found: {library_path}")

    # Inspect the library without importing its data yet.
    with bpy.data.libraries.load(str(library_path), link=False) as (source, target):
        missing = sorted(set(NODE_GROUP_NAMES) - set(source.node_groups))
    if missing:
        raise RuntimeError("Surface Control node library is missing: " + ", ".join(missing))

    # Appending makes local editable copies. Dependencies come along with the
    # requested group.
    before = set(bpy.data.node_groups)
    with bpy.data.libraries.load(str(library_path), link=False) as (source, target):
        target.node_groups = [CONTROL_GROUP_NAME]
    appended = [group for group in bpy.data.node_groups if group not in before]

    group = bpy.data.node_groups.get(CONTROL_GROUP_NAME)
    if group is None or group not in appended or group.bl_idname != 'GeometryNodeTree':
        # Only the groups appended here can reference each other, so remove the
        # partial import as a whole before a later attempt starts again.
        for appended_group in appended:
            bpy.data.node_groups.remove(appended_group)
        raise RuntimeError(f"Could not load the Surface Control node group: {CONTROL_GROUP_NAME}")
    return group
