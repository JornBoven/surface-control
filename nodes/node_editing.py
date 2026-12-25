"""Shared node editing used by controller nodes, simulation and renaming.

edit_tree protects input edits. private_tree_edit handles copying and
recovering shared Blender datablocks and their animation Actions.
"""

from contextlib import contextmanager

import bpy


# ─────────────────────────────────────────────────────────────────────────────
#  Private datablocks and recoverable edits
# ─────────────────────────────────────────────────────────────────────────────

def private_tree(obj, modifier, *, force_copy=False):
    """Copy shared trees and animation before changing names or node settings."""
    tree = modifier.node_group
    # users counts datablock references; library marks externally linked data.
    # Either can mean that editing this tree would affect another object/file.
    if force_copy or tree.users > 1 or tree.library:
        tree = tree.copy()
        tree.use_fake_user = False
        modifier.node_group = tree
    obj.SRF_Free_Properties.nodegroup = tree.name
    # Copying a node tree still shares its animation Action. Isolate that too,
    # retaining the slot that connects this owner to the Action's channels.
    animation = tree.animation_data
    if animation and animation.action and (animation.action.users > 1 or animation.action.library):
        identifier = animation.action_slot.identifier if animation.action_slot else None
        animation.action = animation.action.copy()
        if identifier:
            animation.action_slot = next(slot for slot in animation.action.slots if slot.identifier == identifier)
    return tree


@contextmanager
def private_tree_edit(obj, modifier_name, *, staged=False):
    """Isolate shared data and restore tree ownership if the caller fails.

    This handles datablock copies, not edits inside an existing private tree.
    Use edit_tree for input edits.
    staged=True always works in a disposable copy, even for an unshared tree.
    """
    modifier = obj.modifiers.get(modifier_name)
    if modifier is None or modifier.type != 'NODES' or modifier.node_group is None:
        raise ValueError('Repair the missing controller modifier first')
    original = modifier.node_group
    old_actions = set(bpy.data.actions)
    original_action = original.animation_data.action if original.animation_data else None
    original_slot = original.animation_data.action_slot if original.animation_data else None
    old_name = obj.SRF_Free_Properties.nodegroup
    try:
        tree = private_tree(obj, modifier, force_copy=staged)
        yield tree
    except Exception:
        copied_tree = modifier.node_group
        modifier.node_group = original
        obj.SRF_Free_Properties.nodegroup = old_name
        if copied_tree != original:
            bpy.data.node_groups.remove(copied_tree)
        elif original.animation_data:
            original.animation_data.action = original_action
            if original_slot is not None:
                original.animation_data.action_slot = original_slot
        for action in set(bpy.data.actions) - old_actions:
            if action.users == 0:
                bpy.data.actions.remove(action)
        raise
    else:
        if tree != original and original.users == 0:
            # The copy replaces an unshared original. Reuse the original names so
            # repeated staged edits do not accumulate numeric suffixes.
            tree_name = original.name
            action = tree.animation_data.action if tree.animation_data else None
            bpy.data.node_groups.remove(original)
            tree.name = tree_name
            if (original_action is not None and original_action.users == 0
                    and action is not None and action != original_action):
                action_name = original_action.name
                bpy.data.actions.remove(original_action)
                action.name = action_name
            elif original_action is not None and original_action.users == 0:
                bpy.data.actions.remove(original_action)
            obj.SRF_Free_Properties.nodegroup = tree.name


@contextmanager
def edit_tree(obj, modifier_name, *, staged=False):
    """Restore links/inputs after failed edits; stage destructive edits in a copy."""
    modifier = obj.modifiers.get(modifier_name)
    original = modifier.node_group if modifier and modifier.type == 'NODES' else None
    with private_tree_edit(obj, modifier_name, staged=staged) as tree:
        # A copy can be discarded whole, including deleted nodes and animation.
        if tree != original:
            yield tree
            return
        nodes = set(tree.nodes)
        links = [(link.from_socket, link.to_socket) for link in tree.links]
        layout = {node: (node.parent, tuple(node.location)) for node in nodes}
        values = []
        for node in nodes:
            for socket in node.inputs:
                if hasattr(socket, 'default_value'):
                    value = socket.default_value
                    # Copy vector/color arrays instead of retaining Blender's
                    # live property view. ID references (images/objects) stay as IDs.
                    if hasattr(value, '__len__') and not isinstance(value, (str, bpy.types.ID)):
                        value = tuple(value)
                    values.append((socket, value))
        try:
            yield tree
        except Exception:
            for node, (parent, location) in layout.items():
                node.parent, node.location = parent, location
            for node in list(tree.nodes):
                if node not in nodes:
                    tree.nodes.remove(node)
            for socket, value in values:
                socket.default_value = value
            tree.links.clear()
            for source, target in links:
                tree.links.new(source, target)
            raise


# ─────────────────────────────────────────────────────────────────────────────
#  Find frame contents
# ─────────────────────────────────────────────────────────────────────────────

def inside_frame(node, frame):
    """Include descendants of nested frames, not only direct children."""
    parent = node.parent
    while parent is not None:
        if parent == frame:
            return True
        parent = parent.parent
    return False


# ─────────────────────────────────────────────────────────────────────────────
#  Attribute references and shared-node protection
# ─────────────────────────────────────────────────────────────────────────────

def attribute_references(tree, names):
    """Find literal attribute-name inputs; linked names are user-controlled."""
    sockets = []
    for node in tree.nodes:
        if node.bl_idname not in {'GeometryNodeInputNamedAttribute', 'GeometryNodeStoreNamedAttribute'}:
            continue
        name_socket = node.inputs['Name']
        if not name_socket.is_linked and name_socket.default_value in names:
            sockets.append(name_socket)
    return sockets


def update_attribute_references(tree, renamed):
    """Update weight readers and writers after their vertex groups are renamed."""
    for socket in attribute_references(tree, renamed):
        socket.default_value = renamed[socket.default_value]


def reconnect_outgoing_links(tree, candidates, *, controllers=()):
    """Bypass a removal set before deciding which of its nodes are shared.

    Follow linked inputs through nested frame contents to a surviving source.
    Prefer incoming connections from outside the set. Controllers only pass
    their geometry through; other controller outputs are generated values.
    Sources without a replacement are disconnected, just as when deleting an
    input-less node with reconnect. Actual deletion stays with the caller so
    animation cleanup still sees all of the removed nodes and their data paths.
    """
    candidates = set(candidates)
    controllers = set(controllers)
    outgoing = [link for link in tree.links
                if link.from_node in candidates and link.to_node not in candidates]

    def surviving_source(output):
        pending = [output]
        visited = set()
        while pending:
            socket = pending.pop()
            if socket in visited:
                continue
            visited.add(socket)
            node = socket.node
            if node not in candidates:
                return socket
            if node in controllers and socket.type != 'GEOMETRY':
                continue
            # Blender's mute links provide the ordinary delete/reconnect path.
            # Same-type linked inputs also cover custom passthrough node chains.
            inputs = [link.from_socket for link in node.internal_links
                      if link.to_socket == socket]
            inputs += [value for value in node.inputs
                       if value.type == socket.type and value not in inputs
                       and value.enabled and not value.is_unavailable]
            upstream = [link.from_socket for value in inputs for link in value.links]
            upstream.sort(key=lambda value: value.node in candidates)
            pending.extend(reversed(upstream))
        return None

    # Resolve every bypass against the original graph before changing links.
    replacements = [(link, surviving_source(link.from_socket), link.to_socket)
                    for link in outgoing]
    for link, source, target in replacements:
        tree.links.remove(link)
        if source is not None and source.node != target.node:
            if not any(existing.from_socket == source for existing in target.links):
                tree.links.new(source, target)


def unused_nodes(tree, candidates, *, always_remove=()):
    """Exclude shared consumers, their dependencies and enclosing frames.

    Controller removal can force its main node out after reconnecting outgoing
    links while keeping any supporting nodes still used elsewhere.
    """
    removable = set(candidates)
    # Repeat until no newly protected node is found. Protecting a consumer can
    # reveal another upstream dependency on the next pass.
    while True:
        keep = set()
        for link in tree.links:
            if link.from_node not in removable or link.from_node in always_remove:
                continue
            if link.to_node not in removable:
                keep.add(link.from_node)
        # A frame containing a surviving node must survive as well. Set union
        # combines existing survivors with nodes protected in this pass.
        for child in (set(tree.nodes) - removable) | keep:
            parent = child.parent
            while parent is not None:
                if parent in removable:
                    keep.add(parent)
                parent = parent.parent
        if not keep:
            return removable
        removable.difference_update(keep)
