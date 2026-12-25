"""Calculate controller influence weights and safely replace vertex groups."""

from contextlib import contextmanager

import bpy
import numpy as np

from .geodesic import calculate_geodesic_distances


# ─────────────────────────────────────────────────────────────────────────────
#  Validate and calculate influences
# ─────────────────────────────────────────────────────────────────────────────

def validate_weight_target(obj, item=None):
    """Reject unwritable groups before starting a solve or changing an item."""
    if (obj.type != 'MESH' or obj.mode != 'OBJECT'
            or not obj.is_editable or not obj.data.is_editable):
        raise ValueError("Create vertex groups on an editable mesh in Object Mode")
    group = obj.vertex_groups.get(item.vertexgroup) if item and item.vertexgroup else None
    if group is not None and group.lock_weight:
        raise ValueError("Unlock the controller vertex group before rebuilding it")
    return group


def calculate_weights(obj, placement, surface, *, weight_mode='SURFACE'):
    """Calculate controller weights from its attachment on the filtered surface."""
    # Vertex indices must still refer to the original mesh. A filtered evaluated
    # surface may deform positions, but it must not add or remove vertices.
    if len(surface.positions) != len(obj.data.vertices):
        raise ValueError("Filtered surface data must match the object's vertex count")

    # Find the source point for either distance method.
    source = placement.hits[0]
    if weight_mode == 'SURFACE':
        distances = calculate_geodesic_distances(
            surface.positions, surface.triangles, source.indices, source.weights)
    elif weight_mode == 'VOLUME':
        # Resolve the attachment so both methods use the same point on the surface.
        origin = surface.attachment(source.indices, source.weights).position
        # axis=1 takes the length of each xyz difference, producing one distance
        # per vertex. Euclidean distances can cross disconnected mesh islands.
        distances = np.linalg.norm(np.asarray(surface.positions) - np.asarray(origin), axis=1)
    else:
        raise ValueError("Weight mode must be Surface or Volume")
    # Linear falloff: 1 at the source, 0 at the radius. Clipping also turns
    # infinite distances on disconnected surface islands into zero influence.
    weights = np.clip(1 - distances / placement.radius, 0, 1)
    if weights.shape != (len(obj.data.vertices),) or not np.all(np.isfinite(weights)):
        raise RuntimeError("Distance calculation produced invalid vertex weights")

    return weights


# ─────────────────────────────────────────────────────────────────────────────
#  Name and write vertex groups
# ─────────────────────────────────────────────────────────────────────────────

def vertex_group_name(obj, base, current=None):
    """Keep names unique within Blender's UTF-8 byte limit."""
    existing = {group.name for group in obj.vertex_groups if group != current}
    number = 0
    while True:
        ending = f'.{number:03d}' if number else ''
        # Blender's name limit is in bytes. Reserve the suffix first, then drop
        # any incomplete UTF-8 character left at the truncation boundary.
        available_bytes = 63 - len(ending.encode('utf-8'))
        prefix_bytes = base.encode('utf-8')[:available_bytes]
        prefix = prefix_bytes.decode('utf-8', errors='ignore')
        name = prefix + ending
        if name not in existing:
            return name
        number += 1


def _write_vertex_group(obj, item, weights):
    """Replace memberships inside weight_edit's recovery boundary."""
    group = obj.vertex_groups.get(item.vertexgroup) if item.vertexgroup else None
    if group is None:
        name = item.vertexgroup or f'SRF_{item.name}'
        name = vertex_group_name(obj, name)
        group = obj.vertex_groups.new(name=name)
    else:
        group.remove(list(range(len(obj.data.vertices))))
    # flatnonzero returns the vertex indices with positive influence. Explicitly
    # convert NumPy scalars because Blender's API expects Python ints/floats.
    for index in np.flatnonzero(weights > 0):
        group.add([int(index)], float(weights[index]), 'REPLACE')
    item.vertexgroup = group.name
    return group


def write_vertex_group(obj, item, weights):
    """Safely write a standalone group; larger edits can use weight_edit directly."""
    validate_weight_target(obj, item)
    with weight_edit(obj, item) as write_weights:
        return write_weights(item, weights)


# ─────────────────────────────────────────────────────────────────────────────
#  Recover failed edits and repair missing groups
# ─────────────────────────────────────────────────────────────────────────────

@contextmanager
def weight_edit(obj, item=None):
    """Keep one weight snapshot until all related changes have succeeded.

    Yields write_weights(record, weights). Use it inside the with
    block, then update nodes/bones there too; any failure restores the group.
    Pass item=None when adding a new controller record inside the block.
    The calling action validates the target before calculation or writing;
    this context manager only snapshots and restores the affected data.
    """
    old_reference = item.vertexgroup if item is not None else None
    old_mesh = obj.data
    old_groups = set(obj.vertex_groups)
    active = obj.vertex_groups.active_index
    group = obj.vertex_groups.get(item.vertexgroup) if item and item.vertexgroup else None
    name = group.name if group is not None else None
    memberships = []
    if group is not None:
        for vertex in old_mesh.vertices:
            for membership in vertex.groups:
                if membership.group == group.index:
                    memberships.append((vertex.index, membership.weight))
    try:
        # Objects can share one mesh datablock after duplication. Copy it before
        # writing memberships so the other object's painted weights stay intact.
        if old_mesh.users > 1:
            obj.data = old_mesh.copy()

        def write_weights(record, weights):
            return _write_vertex_group(obj, record, weights)

        # @contextmanager pauses here while the caller runs its with block.
        # An exception from that block resumes in the recovery branch below.
        yield write_weights
    except Exception:
        for current in list(obj.vertex_groups):
            if current not in old_groups:
                obj.vertex_groups.remove(current)
        if group is not None:
            group.name = name
            if obj.data == old_mesh:
                group.remove(list(range(len(obj.data.vertices))))
                for index, weight in memberships:
                    group.add([index], weight, 'REPLACE')
        if obj.data != old_mesh:
            copy = obj.data
            obj.data = old_mesh
            bpy.data.meshes.remove(copy)
        if item is not None:
            item.vertexgroup = old_reference
        obj.vertex_groups.active_index = active
        raise


def repair_weights(context, obj, item):
    """Regenerate a missing group from saved attachments and refresh its readers."""
    from ..modifiers import filtered_modifiers
    from ..surface import Surface
    from ..placement.placement_data import Placement
    from ..nodes.controller_nodes import CONTROLLER_NODE_GROUPS, find_controller_node, refresh_weight_reference
    from ..nodes.node_editing import edit_tree

    old_group = item.vertexgroup
    validate_weight_target(obj, item)
    try:
        with filtered_modifiers(obj), weight_edit(obj, item) as write_weights:
            context.view_layer.update()
            surface = Surface(context, obj)
            if item.position_count != 1:
                raise ValueError('Restore the controller placement before rebuilding weights')
            hit = surface.attachment(item.index_1, item.weights_1)
            placement = Placement(item.type, operation='RADIUS', hits=[hit], radius=item.radius, twist=item.twist)
            placement.validate()
            weights = calculate_weights(
                obj, placement, surface, weight_mode=context.scene.SRF_Free_Properties.weight_mode)
            write_weights(item, weights)
            node = find_controller_node(obj, item)
            if node and node.bl_idname == 'GeometryNodeGroup' and node.node_tree:
                with edit_tree(obj, CONTROLLER_NODE_GROUPS[item.type][1]) as tree:
                    refresh_weight_reference(tree.nodes[item.geonode], item, old_group)
    finally:
        context.view_layer.update()
