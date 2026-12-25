"""Create, save, remove and repair controllers.

Start with save_controller to follow a confirmed modal edit. It coordinates the
item record, weights, nodes and bones; each feature module handles its own data.
"""

from contextlib import ExitStack, nullcontext
from dataclasses import replace

import bpy

from ..controller_types import CONTROLLER_TYPES
from ..surface import Surface
from ..weight.vertex_groups import calculate_weights, validate_weight_target, weight_edit
from ..nodes.controller_nodes import (
    CONTROLLER_NODE_GROUPS, controller_node_setup, update_controller_node, remove_controller_nodes,
    find_controller_node,
)
from ..nodes.node_editing import edit_tree
from .armature import create_control, update_control, edit_bones, removable_bones
from .naming import unique_item_name


# ─────────────────────────────────────────────────────────────────────────────
#  Controller records
# ─────────────────────────────────────────────────────────────────────────────

def active_item(obj):
    """Return the controller selected in the object's UI list, or None."""
    if obj is not None and obj.type == 'MESH' and 0 <= obj.SRF_Free_active_index < len(obj.SRF_Free_items):
        return obj.SRF_Free_items[obj.SRF_Free_active_index]
    return None


def select_item_resources(obj, context):
    """Select existing resources when the object's active controller changes."""
    item = active_item(obj)
    if item is None or not obj.is_editable:
        return

    # Use saved resource names, because their indices need not match the UI list.
    group = obj.vertex_groups.get(item.vertexgroup)
    if group is not None:
        obj.vertex_groups.active_index = group.index

    node = find_controller_node(obj, item)
    frame = node.parent if node is not None else None
    if frame is None or frame.type != 'FRAME' or not node.id_data.is_editable:
        return
    # Follow the saved controller node, so renamed frames work as well.
    tree = node.id_data
    for candidate in tree.nodes:
        candidate.select = candidate == frame
    tree.nodes.active = frame
    obj.modifiers.active = obj.modifiers[CONTROLLER_NODE_GROUPS[item.type][1]]


def add_item(obj, controller_type):
    """Append and select a named controller record, without creating resources."""
    if obj is None or obj.type != 'MESH' or not obj.is_editable:
        raise ValueError("Select an editable mesh object")

    type_names = {identifier: label for identifier, label, description in CONTROLLER_TYPES}

    name = unique_item_name(type_names[controller_type], obj.SRF_Free_items)
    item = obj.SRF_Free_items.add()
    # Direct ID-property assignment bypasses the rename callback while the new
    # record has no resources yet. Later edits through item.name use that callback.
    item['name'] = name
    item['_srf_previous_name'] = name
    item.type = controller_type
    obj.SRF_Free_active_index = len(obj.SRF_Free_items) - 1
    return item


# ─────────────────────────────────────────────────────────────────────────────
#  Prepare and save a confirmed placement
# ─────────────────────────────────────────────────────────────────────────────

def prepare_placement(context, obj, placement, item=None, *, surface=None):
    """Convert preview hits and world-space twist when the user confirms."""
    if surface is None:
        surface = Surface(context, obj)
    if placement.operation == 'RADIUS':
        hits = [surface.attachment(hit.indices, hit.weights) for hit in placement.hits]
    else:
        hits = [surface.attach_hit(hit) for hit in placement.hits]
    # A dataclass copy keeps the preview state separate from the confirmed data.
    result = replace(placement, hits=hits)
    if placement.settings['uses_twist'] and placement.operation != 'PLACEMENT':
        if placement.operation == 'RADIUS' and not placement.radius_edited:
            result.twist = item.twist
        else:
            result.twist = surface.twist_angle(hits[0], placement.world_twist_direction())
    return result


def write_item_settings(obj, placement, item=None):
    """Write already validated placement values for the requested stage."""
    if placement.operation == 'ADD':
        item = add_item(obj, placement.controller_type)
    if placement.operation in {'ADD', 'PLACEMENT'}:
        item.position_count = len(placement.hits)
        hit = placement.hits[0]
        item.position_1 = hit.position
        item.index_1 = hit.indices
        item.weights_1 = hit.weights
    if placement.operation in {'ADD', 'RADIUS'}:
        item.radius = placement.radius
        if placement.settings['uses_twist']:
            item.twist = placement.twist
    return item


def save_controller(context, obj, placement, item=None):
    """Save a modal result while the session's modifier filtering is still active.

    ADD creates resources; RADIUS always rebuilds weights; PLACEMENT preserves
    painted weights. Calculate before writing, then keep recovery contexts open
    until the item, vertex group, nodes and rig have all been updated.
    """
    if placement.operation != 'ADD' and item is None:
        raise ValueError("Select a controller to edit")
    placement.validate()
    generates_weights = placement.operation in {'ADD', 'RADIUS'}
    if generates_weights:
        validate_weight_target(obj, item)
    surface = Surface(context, obj)
    confirmed = prepare_placement(context, obj, placement, item, surface=surface)
    if generates_weights:
        weights = calculate_weights(
            obj, confirmed, surface, weight_mode=context.scene.SRF_Free_Properties.weight_mode)

    previous_active = obj.SRF_Free_active_index
    previous_count = len(obj.SRF_Free_items)
    previous_values = {}
    if placement.operation != 'ADD':
        property_names = ['position_count', 'radius', 'twist', 'vertexgroup']
        for index in range(1, 2):
            for name in ('position', 'index', 'weights'):
                property_names.append(f'{name}_{index}')
        for name in property_names:
            value = getattr(item, name)
            # Blender array properties are views into the record. Store tuples
            # so the snapshot cannot change when the record is overwritten.
            if name.rsplit('_', 1)[-1].isdigit():
                value = tuple(value)
            previous_values[name] = value
    try:
        # ExitStack keeps conditional context managers open together. If any
        # later step fails, their exception handlers restore earlier writes.
        with ExitStack() as changes:
            if generates_weights:
                write_weights = changes.enter_context(weight_edit(obj, item))
            result = write_item_settings(obj, confirmed, item)
            if generates_weights:
                write_weights(result, weights)
            if placement.operation == 'ADD':
                with controller_node_setup(obj, result) as node:
                    create_control(context, obj, result, node)
            elif result.geonode:
                changes.enter_context(update_controller_node(
                    obj, result, placement.operation, previous_values['vertexgroup']))
                changes.enter_context(update_control(context, obj, result, placement.operation))
    except Exception:
        if placement.operation == 'ADD':
            while len(obj.SRF_Free_items) > previous_count:
                obj.SRF_Free_items.remove(len(obj.SRF_Free_items) - 1)
        else:
            for name, value in previous_values.items():
                setattr(item, name, value)
        # Keep the active group restored by resource recovery when the list
        # callback selects its associated resources.
        active_group = obj.vertex_groups.active_index
        obj.SRF_Free_active_index = previous_active
        obj.vertex_groups.active_index = active_group
        obj.update_tag()
        raise
    # Notify Blender that dependent data may need reevaluation. Importing here
    # avoids a module import cycle between actions and missing-data dispatch.
    obj.update_tag()
    from .missing_data import find_missing
    find_missing(obj)
    return result


# ─────────────────────────────────────────────────────────────────────────────
#  Remove and repair resources
# ─────────────────────────────────────────────────────────────────────────────

def remove_controller(context):
    """Remove the active item and resources that no other item still references."""
    obj = context.active_object
    if (obj is None or obj.type != 'MESH' or obj.mode != 'OBJECT'
            or not obj.is_editable or not obj.data.is_editable):
        raise ValueError('Select an editable mesh in Object Mode')
    index = obj.SRF_Free_active_index
    item = active_item(obj)
    if item is None:
        raise ValueError('Select a controller to remove')
    name, reference = item.name, item.geonode
    rig, bones = removable_bones(context, obj, item)
    _, modifier_name = CONTROLLER_NODE_GROUPS[item.type]
    modifier = obj.modifiers.get(modifier_name)
    tree = modifier.node_group if modifier and modifier.type == 'NODES' else None
    old_mesh = obj.data
    try:
        # Reconnect and validate the node chain in a copy before deleting bones.
        # nullcontext is a no-op with block for an item whose tree is already missing.
        tree_changes = edit_tree(obj, modifier_name, staged=True) if tree else nullcontext()
        with tree_changes:
            if tree:
                remove_controller_nodes(obj, item)
            if old_mesh.users > 1 and item.vertexgroup:
                obj.data = old_mesh.copy()
            if bones:
                with edit_bones(context, rig) as edit:
                    for bone_name in bones:
                        bone = edit.get(bone_name)
                        if bone is not None:
                            edit.remove(bone)
            resource = item.vertexgroup
            shared = any(other != item and other.vertexgroup == resource for other in obj.SRF_Free_items)
            if resource and not shared:
                group = obj.vertex_groups.get(resource)
                if group is not None:
                    obj.vertex_groups.remove(group)
    except Exception:
        item.geonode = reference
        if obj.data != old_mesh:
            copy = obj.data
            obj.data = old_mesh
            bpy.data.meshes.remove(copy)
        raise
    obj.SRF_Free_items.remove(index)
    obj.SRF_Free_active_index = max(0, min(index, len(obj.SRF_Free_items) - 1))
    return name


def repair_controller_resources(context, obj, item, issue):
    """Coordinate feature repairs and restore records if a later step fails."""
    from ..nodes.controller_nodes import repair_controller_node, ensure_weight_reader
    from ..nodes.organize import organize_nodes

    _, modifier_name = CONTROLLER_NODE_GROUPS[item.type]
    reference_names = ('geonode', 'bone', 'surface_bone', 'armature')
    old_references = {key: getattr(item, key) for key in reference_names}
    old_name, old_previous_name = item.name, item.get('_srf_previous_name')
    repair_control = False
    try:
        with edit_tree(obj, modifier_name, staged=True) as tree:
            node = tree.nodes.get(item.geonode) if item.geonode else None
            if issue == 'node_group':
                node = repair_controller_node(context, obj, item)
                repair_control = True
            elif node is None or node.bl_idname != 'GeometryNodeGroup' or node.node_tree is None:
                raise ValueError('Restore the controller node first')
            elif issue == 'weight_input':
                if not item.vertexgroup or item.vertexgroup not in obj.vertex_groups:
                    raise ValueError('Restore the weights first')
                ensure_weight_reader(item, node)
            elif issue in {'bone', 'drivers'}:
                repair_control = True
            else:
                raise ValueError('This item has no supported missing data to repair')
            organize_nodes(obj)
            if repair_control:
                create_control(context, obj, item, node, repair=True)
    except Exception:
        item['name'] = old_name
        if old_previous_name is not None:
            item['_srf_previous_name'] = old_previous_name
        for key, value in old_references.items():
            setattr(item, key, value)
        raise
