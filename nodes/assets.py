"""Load the controller node groups bundled with Surface Control."""

from pathlib import Path
import re

import bpy

# ─────────────────────────────────────────────────────────────────────────────
#  Constants
# ─────────────────────────────────────────────────────────────────────────────

NODE_GROUP_LIBRARY_PATH = (
    Path(__file__).resolve().parents[1] / "assets" / "node_groups" / "node_groups.blend"
)

# Library group name -> local datablock name. Surface Control Pro appends groups
# under their library names and reuses them by name, so this edition keeps its
# own local names. Neither edition then picks up the other's definitions.
NODE_GROUP_NAMES = {
    'SRF_Control': 'SRF_Free_Control',
    'SRF_Surface_Transform': 'SRF_Free_Surface_Transform',
}
CONTROL_GROUP_NAME = NODE_GROUP_NAMES['SRF_Control']

# Blender resolves name collisions by adding a numeric suffix such as ".001".
_NUMBER_SUFFIX = re.compile(r'\.\d{3,}$')


# ─────────────────────────────────────────────────────────────────────────────
#  Load bundled node groups
# ─────────────────────────────────────────────────────────────────────────────

def ensure_node_groups():
    """Append the controller definition if needed and return it.

    An existing SRF_Free_Control group is reused by name, preserving any user
    edits. Otherwise SRF_Control and its nested group are appended as new local
    datablocks and renamed to this edition's names.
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
    # requested group; a name collision gives the copy a numeric suffix.
    before = set(bpy.data.node_groups)
    with bpy.data.libraries.load(str(library_path), link=False) as (source, target):
        target.node_groups = ['SRF_Control']
    appended = [group for group in bpy.data.node_groups if group not in before]
    for group in appended:
        local_name = NODE_GROUP_NAMES.get(_NUMBER_SUFFIX.sub('', group.name))
        if local_name is not None:
            group.name = local_name

    group = bpy.data.node_groups.get(CONTROL_GROUP_NAME)
    if group is None or group not in appended or group.bl_idname != 'GeometryNodeTree':
        # Only the groups appended here can reference each other, so remove the
        # partial import as a whole before a later attempt starts again.
        for appended_group in appended:
            bpy.data.node_groups.remove(appended_group)
        raise RuntimeError(f"Could not load the Surface Control node group: {CONTROL_GROUP_NAME}")
    return group
