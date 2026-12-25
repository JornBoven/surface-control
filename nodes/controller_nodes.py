"""Create framed controller nodes and connect them into the modifier's chain."""

import math
from contextlib import contextmanager

import bpy

from ..modifiers import CONTROLLERS_NAME, ensure_modifier, geometry_endpoints
from ..controllers.naming import unique_item_name
from ..controller_types import CONTROLLER_FRAME_COLORS, SIMULATION_CONTROLLER_TYPES
from .assets import CONTROL_GROUP_NAME, ensure_node_groups
from .organize import organize_nodes, position_controller_frames


# Controller type -> (definition node group, modifier holding its nodes).
CONTROLLER_NODE_GROUPS = {
    'CONTROLLER': (CONTROL_GROUP_NAME, CONTROLLERS_NAME),
}


# ─────────────────────────────────────────────────────────────────────────────
#  Controller inputs and supporting nodes
# ─────────────────────────────────────────────────────────────────────────────

def set_triangle_attachment(node, indices, weights, panel_name='Data', weight_name='Indices_Weight'):
    """Write the attachment through the inputs of the controller's Data panel."""
    # The interface panel identifies the attachment inputs; the socket
    # identifier finds the matching input on this node instance.
    sockets = {}
    for socket in node.node_tree.interface.items_tree:
        if socket.item_type != 'SOCKET' or socket.in_out != 'INPUT':
            continue
        if socket.parent is not None and socket.parent.name == panel_name:
            sockets[socket.name] = node.inputs[socket.identifier]
    for number, index in enumerate(indices, start=1):
        sockets[f'Index {number}'].default_value = index
    sockets[weight_name].default_value = weights


def set_controller_inputs(node, item, *, operation='ADD'):
    """Update the confirmed stage, leaving all other controller inputs intact."""
    if operation != 'RADIUS':
        set_triangle_attachment(node, item.index_1, item.weights_1)
    if operation != 'PLACEMENT':
        node.inputs['Twist'].default_value = item.twist
    # Radius acts through the vertex-group weights rather than a node input.


def ensure_weight_reader(item, node):
    """Reuse the connected weight reader, including one the user renamed."""
    if not item.vertexgroup:
        raise ValueError("Create the controller's vertex group before its node setup")
    for link in node.inputs['Weight'].links:
        source = link.from_node
        if (source.bl_idname == 'GeometryNodeInputNamedAttribute' and source.data_type == 'FLOAT'
                and link.from_socket == source.outputs['Attribute']
                and not source.inputs['Name'].is_linked
                and source.inputs['Name'].default_value == item.vertexgroup):
            return source
    attribute = node.id_data.nodes.new('GeometryNodeInputNamedAttribute')
    attribute.name = f'{node.name}_Weight'
    attribute.data_type = 'FLOAT'
    attribute.inputs['Name'].default_value = item.vertexgroup
    attribute.parent = node.parent
    attribute.width = 160
    attribute.location = (30, node.location.y - 200)
    node.id_data.links.new(attribute.outputs['Attribute'], node.inputs['Weight'])
    return attribute


# ─────────────────────────────────────────────────────────────────────────────
#  Connect controllers in the modifier graph
# ─────────────────────────────────────────────────────────────────────────────

def valid_controller_node(node, item):
    """Whether this node is the item's framed controller-definition node."""
    return (node is not None and node.bl_idname == 'GeometryNodeGroup' and node.node_tree is not None
            and node.node_tree.name == CONTROLLER_NODE_GROUPS[item.type][0]
            and node.parent is not None and node.parent.type == 'FRAME')


def connect_controller_nodes(obj):
    """Chain tracked controller nodes in list order between Group Input and Output.

    With no controllers left, Group Input connects directly to Group Output.
    Existing input values are kept, simulation connections are left untouched
    and only tracked controllers take part, leaving unrelated nodes alone.
    """
    tree = obj.modifiers[CONTROLLERS_NAME].node_group
    nodes = []
    for record in obj.SRF_Free_items:
        if not record.geonode:
            continue
        node = tree.nodes.get(record.geonode)
        if node is None:
            continue
        if not valid_controller_node(node, record):
            raise ValueError(f'{record.geonode} is not a valid controller node setup')
        if node not in nodes:
            nodes.append(node)

    source, target = geometry_endpoints(tree)
    if source is None or target is None:
        raise ValueError('Repair the controller modifier: its Geometry input or output is missing')
    geometry = source.outputs['Geometry']
    for node in nodes:
        tree.links.new(geometry, node.inputs['Geometry'])
        geometry = node.outputs['Geometry']
    tree.links.new(geometry, target.inputs['Geometry'])
    position_controller_frames(tree, nodes, source, target)


# ─────────────────────────────────────────────────────────────────────────────
#  Create nodes with failure recovery
# ─────────────────────────────────────────────────────────────────────────────

def setup_controller_node(obj, item):
    """Create or reconnect one controller node without changing its saved inputs."""
    with controller_node_setup(obj, item) as node:
        return node


@contextmanager
def controller_node_setup(obj, item):
    """Keep node changes reversible until the caller finishes creating resources.

    A failure inside the caller's with block also restores nodes and modifiers.
    """
    old_modifiers = list(obj.modifiers)
    old_modifier_groups = [(modifier, modifier.node_group) for modifier in old_modifiers
                           if modifier.type == 'NODES']
    old_trees = set(bpy.data.node_groups)
    old_actions = set(bpy.data.actions)
    old_animation = {}
    for _, tree in old_modifier_groups:
        if tree and tree.animation_data:
            animation = tree.animation_data
            old_animation[tree] = (animation.action, animation.action_slot)
    settings = obj.SRF_Free_Properties
    old_tree_name = settings.nodegroup
    old_reference = item.name, item.geonode, item.get('_srf_previous_name')
    tree = None
    old_nodes = set()
    old_links = set()
    old_positions = {}
    try:
        # A valid modifier does not guarantee that the definition is present.
        definition = ensure_node_groups()
        ensure_modifier(obj)
        tree = obj.modifiers[CONTROLLERS_NAME].node_group
        old_nodes = set(tree.nodes)
        old_links = {(link.from_socket, link.to_socket) for link in tree.links}
        old_positions = {node: (node.parent, tuple(node.location)) for node in tree.nodes}
        node = tree.nodes.get(item.geonode) if item.geonode else None
        if node is not None:
            if (node.bl_idname != 'GeometryNodeGroup' or node.node_tree != definition
                    or node.parent is None or node.parent.type != 'FRAME'):
                raise ValueError(f"{item.geonode} is already used by a different node setup")
            node.parent.use_custom_color = True
            node.parent.color = CONTROLLER_FRAME_COLORS[item.type]
            connect_controller_nodes(obj)
            organize_nodes(obj)
            yield node
            return

        other_items = [other for other in obj.SRF_Free_items if other != item]
        name = unique_item_name(item.name, other_items + list(tree.nodes))
        frame = tree.nodes.new('NodeFrame')
        node = tree.nodes.new('GeometryNodeGroup')
        node.node_tree = definition
        node.name = name
        node.width = 240
        frame.name = f'{node.name}_Setup'
        frame.label = node.name
        frame.use_custom_color = True
        frame.color = CONTROLLER_FRAME_COLORS[item.type]
        node.parent = frame
        node.location = (250, -40)
        set_controller_inputs(node, item)
        ensure_weight_reader(item, node)
        # Direct ID-property assignment avoids running the rename callback
        # while the controller's resources are still being created.
        item['name'] = node.name
        item['_srf_previous_name'] = node.name
        item.geonode = node.name
        connect_controller_nodes(obj)
        organize_nodes(obj)
        # The caller creates related resources inside this with block. Exceptions
        # from that block return here and trigger the same rollback as setup errors.
        yield node
    except Exception:
        if tree is not None:
            # Restore parents before removing new frames that may contain old nodes.
            for node, (parent, location) in old_positions.items():
                node.parent = parent
                node.location = location
            for node in list(tree.nodes):
                if node not in old_nodes:
                    tree.nodes.remove(node)
            for link in list(tree.links):
                if (link.from_socket, link.to_socket) not in old_links:
                    tree.links.remove(link)
            remaining = {(link.from_socket, link.to_socket) for link in tree.links}
            for source, target in old_links - remaining:
                tree.links.new(source, target)
        # Restore modifier references before removing newly created trees.
        for modifier, original in old_modifier_groups:
            modifier.node_group = original
        for original, (action, slot) in old_animation.items():
            original.animation_data.action = action
            if slot is not None:
                original.animation_data.action_slot = slot
        for modifier in list(obj.modifiers):
            if modifier not in old_modifiers:
                obj.modifiers.remove(modifier)
        for index, modifier in enumerate(old_modifiers):
            obj.modifiers.move(obj.modifiers.find(modifier.name), index)
        settings.nodegroup = old_tree_name
        item['name'], item.geonode, previous_name = old_reference
        if previous_name is not None:
            item['_srf_previous_name'] = previous_name
        # Remove trees, copies and definitions created by this attempt. Removing
        # an unused definition can leave its nested group unused, so repeat.
        removed = True
        while removed:
            removed = False
            for group in [group for group in bpy.data.node_groups if group not in old_trees]:
                if group.users == 0:
                    bpy.data.node_groups.remove(group)
                    removed = True
        for action in set(bpy.data.actions) - old_actions:
            if action.users == 0:
                bpy.data.actions.remove(action)
        raise


# ─────────────────────────────────────────────────────────────────────────────
#  Find, update, remove and repair existing nodes
# ─────────────────────────────────────────────────────────────────────────────

def find_controller_node(obj, item):
    """Find the node recorded by this UI-list item, regardless of node selection."""
    _, modifier_name = CONTROLLER_NODE_GROUPS[item.type]
    modifier = obj.modifiers.get(modifier_name)
    if modifier is None or modifier.type != 'NODES':
        return None
    tree = modifier.node_group
    if tree is None or not item.geonode:
        return None
    return tree.nodes.get(item.geonode)


def refresh_weight_reference(node, item, previous_name=None):
    """Follow weight-group renames without replacing custom branches."""
    from .node_editing import update_attribute_references
    if previous_name:
        update_attribute_references(node.id_data, {previous_name: item.vertexgroup})
    if not node.inputs['Weight'].is_linked:
        ensure_weight_reader(item, node)


def remove_controller_nodes(obj, item):
    """Bypass outgoing frame links, then remove the controller's owned contents."""
    from .node_editing import inside_frame, reconnect_outgoing_links, unused_nodes
    _, modifier_name = CONTROLLER_NODE_GROUPS[item.type]
    tree = obj.modifiers[modifier_name].node_group
    node = tree.nodes.get(item.geonode) if item.geonode else None
    if node is not None and not any(other != item and other.geonode == item.geonode
                                    for other in obj.SRF_Free_items):
        if node.bl_idname != 'GeometryNodeGroup':
            raise ValueError('The controller node name is used by another node; rename it before removing this item')
        frame = node.parent
        nodes_to_remove = {node}
        other_nodes = set()
        for other in obj.SRF_Free_items:
            if other != item and other.geonode:
                other_nodes.add(tree.nodes.get(other.geonode))
        if frame and frame.type == 'FRAME':
            frame_is_shared = any(other and inside_frame(other, frame) for other in other_nodes)
            if not frame_is_shared:
                nodes_to_remove |= {child for child in tree.nodes if inside_frame(child, frame)} | {frame}
        reconnect_outgoing_links(tree, nodes_to_remove, controllers={node})
        nodes_to_remove = unused_nodes(tree, nodes_to_remove, always_remove={node})
        animation = tree.animation_data
        if animation:
            prefixes = tuple(child.path_from_id() + '.' for child in nodes_to_remove)
            for driver in list(animation.drivers):
                if driver.data_path.startswith(prefixes):
                    tree.driver_remove(driver.data_path, driver.array_index)
            if animation.action:
                from bpy_extras.anim_utils import action_get_channelbag_for_slot
                for slot in animation.action.slots:
                    channelbag = action_get_channelbag_for_slot(animation.action, slot)
                    if channelbag:
                        for curve in list(channelbag.fcurves):
                            if curve.data_path.startswith(prefixes):
                                channelbag.fcurves.remove(curve)
        # Remove contents before their frames so Blender does not reparent them
        # while we are still deciding which resources to remove.
        for child in sorted(nodes_to_remove, key=lambda child: child.type == 'FRAME'):
            tree.nodes.remove(child)
    item.geonode = ''
    connect_controller_nodes(obj)
    organize_nodes(obj)


@contextmanager
def update_controller_node(obj, item, operation, previous_group):
    """Keep node edits reversible until the weight and rig edits also succeed."""
    from .node_editing import edit_tree
    _, modifier_name = CONTROLLER_NODE_GROUPS[item.type]
    with edit_tree(obj, modifier_name) as tree:
        node = tree.nodes.get(item.geonode)
        if (node is None or node.bl_idname != 'GeometryNodeGroup' or node.node_tree is None
                or node.node_tree.name != CONTROLLER_NODE_GROUPS[item.type][0]):
            raise ValueError('Repair the missing controller node before adjusting it')
        set_controller_inputs(node, item, operation=operation)
        if operation == 'RADIUS':
            refresh_weight_reference(node, item, previous_group)
        yield node


def repair_controller_modifier(obj):
    """Restore the modifier and its Geometry endpoints, then rebuild the chain.

    The chain is only rebuilt when every tracked node is still a valid setup;
    their own warnings repair the others first.
    """
    from .node_editing import edit_tree
    modifier = ensure_modifier(obj)
    tree = modifier.node_group
    nodes = [(tree.nodes.get(item.geonode), item) for item in obj.SRF_Free_items if item.geonode]
    if all(valid_controller_node(node, item) for node, item in nodes if node is not None):
        with edit_tree(obj, CONTROLLERS_NAME):
            connect_controller_nodes(obj)
            organize_nodes(obj)
    return modifier


def repair_controller_node(context, obj, item):
    """Restore the saved controller definition and frame, then reconnect it."""
    node = find_controller_node(obj, item)
    if node is not None:
        if node.bl_idname != 'GeometryNodeGroup':
            raise ValueError('The controller node name is used by another node; rename it before repairing')
        definition = ensure_node_groups()
        if node.node_tree != definition:
            node.node_tree = definition
            set_controller_inputs(node, item)
        if node.parent is None or node.parent.type != 'FRAME':
            frame = node.id_data.nodes.new('NodeFrame')
            frame.name, frame.label = f'{node.name}_Setup', item.name
            frame.use_custom_color = True
            frame.color = CONTROLLER_FRAME_COLORS[item.type]
            node.parent = frame
    node = setup_controller_node(obj, item)
    refresh_weight_reference(node, item)
    organize_nodes(obj)
    return node


# ─────────────────────────────────────────────────────────────────────────────
#  Simulation settings
# ─────────────────────────────────────────────────────────────────────────────

def set_simulation_settings(obj, controller_type, *, damp, stiffness, maximum, max_from_radius=True):
    """Validate the entire batch, then replace the four simulation input values."""
    if controller_type not in SIMULATION_CONTROLLER_TYPES:
        raise ValueError('This controller type does not support simulation')
    if not all(math.isfinite(value) and 0 <= value <= 1 for value in (damp, stiffness)):
        raise ValueError('Damp and Stiffness must be between 0 and 1')
    if not max_from_radius and (not math.isfinite(maximum) or maximum < 0):
        raise ValueError('Max must be a finite, non-negative distance')
    items = [item for item in obj.SRF_Free_items if item.type == controller_type]
    if not items:
        raise ValueError('No matching controllers on this object')
    group_name, modifier_name = CONTROLLER_NODE_GROUPS[controller_type]
    from .node_editing import edit_tree
    with edit_tree(obj, modifier_name) as tree:
        targets = []
        for item in items:
            node = tree.nodes.get(item.geonode)
            if (node is None or node.bl_idname != 'GeometryNodeGroup' or node.node_tree is None
                    or node.node_tree.name != group_name
                    or any(name not in node.inputs for name in ('Simulation', 'Damp', 'Stiffness', 'Max'))):
                raise ValueError(f'Repair the controller node for {item.name} before setting simulation')
            maximum_value = item.radius * .2 if max_from_radius else maximum
            if not math.isfinite(maximum_value) or maximum_value < 0:
                raise ValueError(f'{item.name} needs a valid radius before setting simulation')
            targets.append((node, maximum_value))
        for node, maximum_value in targets:
            for name, value in (('Simulation', True), ('Damp', damp),
                                ('Stiffness', stiffness), ('Max', maximum_value)):
                socket = node.inputs[name]
                for link in list(socket.links):
                    tree.links.remove(link)
                socket.default_value = value
    return len(items)
