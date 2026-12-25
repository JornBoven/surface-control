"""Set up the object's Surface Control Geometry Nodes modifier."""

import bpy
from contextlib import contextmanager, ExitStack

# ─────────────────────────────────────────────────────────────────────────────
#  Constants
# ─────────────────────────────────────────────────────────────────────────────

CONTROLLERS_NAME = "SRF_Controllers"

# Modifier types that may change mesh vertex or polygon indices.
INDEX_CHANGING_MODIFIER_TYPES = frozenset({
    'ARRAY',
    'BEVEL',
    'BOOLEAN',
    'BUILD',
    'DECIMATE',
    'EDGE_SPLIT',
    'EXPLODE',
    'FLUID',
    'MASK',
    'MESH_TO_VOLUME',
    'MIRROR',
    'MULTIRES',
    'OCEAN',
    'PARTICLE_INSTANCE',
    'PARTICLE_SYSTEM',
    'REMESH',
    'SCREW',
    'SKIN',
    'SOLIDIFY',
    'SUBSURF',
    'TRIANGULATE',  # Changes polygon indices, while preserving vertices.
    'VOLUME_TO_MESH',
    'WELD',
    'WIREFRAME',
})

# ─────────────────────────────────────────────────────────────────────────────
#  Temporarily filter the evaluated surface
# ─────────────────────────────────────────────────────────────────────────────

def restore_modifier(modifier, visible, driver, muted):
    """Restore modifier visibility and its driver's saved state."""
    modifier.show_viewport = visible
    if driver is not None:
        driver.mute = muted
        driver.id_data.update_tag()


@contextmanager
def filtered_modifiers(obj):
    """Temporarily disable the controller and index-changing modifiers."""
    # ExitStack restores each modifier even if the caller raises an exception.
    # Visibility drivers must also be muted or evaluation could re-enable them.
    with ExitStack() as stack:
        drivers = obj.animation_data.drivers if obj.animation_data else None
        for modifier in obj.modifiers:
            is_surface_modifier = modifier.type == 'NODES' and modifier.name == CONTROLLERS_NAME
            if modifier.type not in INDEX_CHANGING_MODIFIER_TYPES and not is_surface_modifier:
                continue
            driver = None
            if drivers is not None:
                driver = drivers.find(modifier.path_from_id('show_viewport'))
            old_muted = driver.mute if driver else None
            stack.callback(restore_modifier, modifier, modifier.show_viewport, driver, old_muted)
            if driver is not None:
                driver.mute = True
            modifier.show_viewport = False
        obj.update_tag()
        yield


# ─────────────────────────────────────────────────────────────────────────────
#  Create the controller tree
# ─────────────────────────────────────────────────────────────────────────────

def geometry_endpoints(tree):
    """Find the Group Input and active Group Output that carry the Geometry chain."""
    sources = [node for node in tree.nodes
               if node.bl_idname == 'NodeGroupInput' and 'Geometry' in node.outputs]
    targets = [node for node in tree.nodes
               if node.bl_idname == 'NodeGroupOutput' and node.is_active_output
               and 'Geometry' in node.inputs]
    # Prefer unframed nodes, which the layout keeps on either side of the frames.
    sources.sort(key=lambda node: node.parent is not None)
    targets.sort(key=lambda node: node.parent is not None)
    return (sources[0] if sources else None), (targets[0] if targets else None)


def ensure_geometry_interface(tree):
    """Restore the Geometry sockets and the input/output nodes the chain needs.

    A new tree gets a direct input-to-output link. Existing nodes, links and
    other interface sockets are left as they are.
    """
    sockets = {(item.in_out, item.name) for item in tree.interface.items_tree
               if item.item_type == 'SOCKET' and item.socket_type == 'NodeSocketGeometry'}
    if ('INPUT', 'Geometry') not in sockets:
        socket = tree.interface.new_socket(name='Geometry', in_out='INPUT',
                                           socket_type='NodeSocketGeometry')
        tree.interface.move(socket, 0)
    if ('OUTPUT', 'Geometry') not in sockets:
        socket = tree.interface.new_socket(name='Geometry', in_out='OUTPUT',
                                           socket_type='NodeSocketGeometry')
        tree.interface.move(socket, 0)
    source, target = geometry_endpoints(tree)
    created = False
    if source is None:
        source = tree.nodes.new('NodeGroupInput')
        source.location = (0, 0)
        created = True
    if target is None:
        target = tree.nodes.new('NodeGroupOutput')
        target.is_active_output = True
        target.location = (source.location.x + source.width + 100, source.location.y)
        created = True
    if created and not target.inputs['Geometry'].is_linked:
        tree.links.new(source.outputs['Geometry'], target.inputs['Geometry'])
    return source, target


def new_controller_tree(obj):
    """Create an empty modifier tree named after its owning object."""
    tree = bpy.data.node_groups.new(f'{CONTROLLERS_NAME}_{obj.name}', 'GeometryNodeTree')
    # is_modifier lets the modifier's node-group picker list this tree.
    tree.is_modifier = True
    ensure_geometry_interface(tree)
    return tree


# ─────────────────────────────────────────────────────────────────────────────
#  Create, repair and order the modifier
# ─────────────────────────────────────────────────────────────────────────────

def ensure_modifier(obj):
    """Return the SRF_Controllers modifier with an object-owned node tree.

    A new modifier is placed before the first index-changing modifier; an
    existing one keeps its place in the stack. A missing tree is restored from
    the saved reference, or created. Shared trees and their animation are copied
    first; the nested controller definitions remain shared.
    """
    from .nodes.node_editing import private_tree

    if obj is None or obj.type != 'MESH' or not obj.is_editable:
        raise ValueError("Surface Control requires an editable mesh object")

    settings = obj.SRF_Free_Properties
    modifier = obj.modifiers.get(CONTROLLERS_NAME)

    # Never take over a different modifier just because its name matches.
    if modifier is not None and modifier.type != 'NODES':
        raise ValueError(f"{CONTROLLERS_NAME} is already used by a non-Geometry Nodes modifier")

    # A complete setup only needs its datablocks isolated before editing.
    if (modifier is not None and modifier.node_group is not None
            and modifier.node_group.name == settings.nodegroup):
        tree = private_tree(obj, modifier)
        ensure_geometry_interface(tree)
        return modifier

    tree = modifier.node_group if modifier is not None else None
    if tree is None and settings.nodegroup:
        tree = bpy.data.node_groups.get(settings.nodegroup)
    if tree is not None and tree.bl_idname != 'GeometryNodeTree':
        raise ValueError(f"{settings.nodegroup or tree.name} must be a Geometry Nodes group")
    if tree is None:
        tree = new_controller_tree(obj)

    created = modifier is None
    if created:
        modifier = obj.modifiers.new(name=CONTROLLERS_NAME, type='NODES')
    modifier.node_group = tree
    tree = private_tree(obj, modifier)
    tree.use_fake_user = False
    ensure_geometry_interface(tree)

    if created:
        # Attachments use original mesh indices, so the controllers must run
        # before any modifier that changes them. Other modifiers keep their order.
        ordered = [candidate for candidate in obj.modifiers if candidate != modifier]
        target_index = len(ordered)
        for index, candidate in enumerate(ordered):
            if candidate.type in INDEX_CHANGING_MODIFIER_TYPES:
                target_index = index
                break
        current_index = obj.modifiers.find(modifier.name)
        if current_index != target_index:
            obj.modifiers.move(current_index, target_index)
    return modifier
