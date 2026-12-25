"""Control bones, their shared widget, and links to the controller node."""

import bpy
from contextlib import contextmanager


# ─────────────────────────────────────────────────────────────────────────────
#  Shared armature and widget
# ─────────────────────────────────────────────────────────────────────────────

ARMATURE_NAME = 'SRF_armature'
WIDGET_NAME = 'SRF_Control_Widget'


def ensure_armature(scene):
    """Use the assigned scene armature, or create one if unset or deleted."""
    settings = scene.SRF_Free_Properties
    if settings.armature is not None and settings.armature.name in scene.objects:
        return settings.armature
    # Blender separates the armature datablock (bones) from the scene object
    # (transform, visibility and collection membership).
    data = bpy.data.armatures.new(ARMATURE_NAME)
    armature = bpy.data.objects.new(ARMATURE_NAME, data)
    scene.collection.objects.link(armature)
    settings.armature = armature
    return armature


def ensure_control_widget():
    """Keep the edge-only unit pyramid widget in the blend file, outside collections."""
    widget = bpy.data.objects.get(WIDGET_NAME)
    if widget is None:
        vertices = [(-.5, 0, -.5), (.5, 0, -.5), (.5, 0, .5), (-.5, 0, .5), (0, 1, 0)]
        edges = [(0, 1), (1, 2), (2, 3), (3, 0), (0, 4), (1, 4), (2, 4), (3, 4)]
        mesh = bpy.data.meshes.new(WIDGET_NAME)
        mesh.from_pydata(vertices, edges, [])
        mesh.update()
        widget = bpy.data.objects.new(WIDGET_NAME, mesh)
    elif widget.type != 'MESH':
        raise ValueError(f'{WIDGET_NAME} already exists but is not a mesh object')
    # The widget is intentionally not linked into a scene collection. A fake
    # user keeps this reusable datablock when Blender saves the blend file.
    widget.use_fake_user = True
    return widget


# ─────────────────────────────────────────────────────────────────────────────
#  Connect the control bone to node inputs
# ─────────────────────────────────────────────────────────────────────────────

def remove_control_drivers(sockets):
    """Remove every animated component from the listed vector inputs."""
    for socket in sockets:
        socket.driver_remove('default_value')


def drive_control_transforms(node, armature, control):
    """Use local bone channels so inherited surface motion is not applied twice."""
    driven = []
    try:
        sockets = driven_sockets(node)
        for socket, name, property_name in zip(
                sockets, ('Translation', 'Rotation', 'Scale'), ('location', 'rotation_euler', 'scale')):
            if socket is None:
                raise ValueError(f'Missing Driven Transforms input: {name}')
            driven.append(socket)
            for axis in range(3):
                driver = socket.driver_add('default_value', axis).driver
                # With one SINGLE_PROP variable, SUM copies the corresponding
                # local pose channel directly into this vector component.
                driver.type = 'SUM' 
                for variable in list(driver.variables):
                    driver.variables.remove(variable)
                variable = driver.variables.new()
                variable.name = 'local_transform'
                variable.type = 'SINGLE_PROP'
                variable.targets[0].id = armature
                # path_from_id supplies Blender's escaped RNA path, including
                # the bone name. The final index selects X, Y or Z.
                variable.targets[0].data_path = f'{control.path_from_id(property_name)}[{axis}]'
    except Exception:
        remove_control_drivers(driven)
        raise
    return driven


# ─────────────────────────────────────────────────────────────────────────────
#  Create or repair the bone pair
# ─────────────────────────────────────────────────────────────────────────────

def create_control(context, obj, item, node, *, repair=False):
    """Create the surface/control bone pair, restoring the user's context afterward.

    The surface bone follows the mesh; its child control bone holds the user's
    offset. Creation sizes new bones once. Repair reuses existing bones and
    preserves their pose. Failed work is undone before node setup rolls back.
    """
    settings = context.scene.SRF_Free_Properties
    previous_armature = settings.armature
    existing_rig = existing_control = existing_surface = None
    if repair:
        existing_rig, existing_control, existing_surface = control_pair(obj, item, node)
    before_armatures = set(bpy.data.objects)
    armature = existing_rig or ensure_armature(context.scene)
    new_armature = armature not in before_armatures
    control_name = existing_control.name if existing_control else ''
    surface_name = existing_surface.name if existing_surface else ''
    old_references = item.bone, item.surface_bone, item.armature
    old_collections = {}
    if armature.type == 'ARMATURE':
        for collection in armature.data.collections_all:
            old_collections[collection] = (collection.is_visible, collection.is_solo)
    old_widget = bpy.data.objects.get(WIDGET_NAME)
    widget = None
    bone_names = []
    driven = []
    failed = True
    constraint = None
    constraint_values = None
    old_parent = None
    old_shape = None
    if existing_control is not None:
        if existing_control.parent is not None:
            old_parent = existing_control.parent.name
        old_shape = (existing_control.custom_shape, existing_control.use_custom_shape_bone_size)
    try:
        # A newly linked armature is not in the view-layer cache until it updates.
        context.view_layer.update()
        if (armature.type != 'ARMATURE' or not armature.is_editable or not armature.data.is_editable
                or armature.mode != 'OBJECT' or armature.name not in context.view_layer.objects):
            raise ValueError('The controller armature must be editable, in Object Mode and in the current view layer')
        if repair and armature.data.users > 1:
            raise ValueError('Make the armature data single-user before repairing control bones')
        widget = ensure_control_widget()
        with edit_bones(context, armature) as bones:
            surface = bones.get(surface_name)
            if surface is None:
                surface = bones.new(item.surface_bone or f'SRF_Surface_{item.name}')
                bone_names.append(surface.name)
                surface.head = (0, 0, 0)
                surface.tail = (0, item.radius * .25, 0)
            control = bones.get(control_name)
            if control is None:
                control = bones.new(item.bone or f'SRF_Control_{item.name}')
                bone_names.append(control.name)
                control.head = (0, 0, 0)
                control.tail = (0, item.radius * .3, 0)
            control.parent = surface
            surface_name, control_name = surface.name, control.name

        # Edit bones define structure. Pose bones expose animation, constraints
        # and custom shapes after returning to Object Mode.
        surface = armature.pose.bones[surface_name]
        control = armature.pose.bones[control_name]
        if control.name in bone_names or control.custom_shape is None:
            control.custom_shape = widget
            control.use_custom_shape_bone_size = True
        if control.name in bone_names:
            control.bone.color.palette = 'THEME12'
            control.color.palette = 'THEME12'
        for bone, name, visible in ((surface.bone, 'SRF_Surface', False), (control.bone, 'SRF_Control', True)):
            if bone.name not in bone_names:
                continue
            collection = armature.data.collections_all.get(name)
            if collection is None:
                collection = armature.data.collections.new(name)
            collection.is_visible = visible
            if not visible:
                collection.is_solo = False
            for previous in list(bone.collections):
                previous.unassign(bone)
            collection.assign(bone)
        for bone in (surface, control):
            if bone.name in bone_names:
                bone.rotation_mode = 'XYZ'
        constraint = next((candidate for candidate in surface.constraints
                           if candidate.type == 'GEOMETRY_ATTRIBUTE' and candidate.target == obj), None)
        if constraint is None:
            constraint = surface.constraints.new('GEOMETRY_ATTRIBUTE')
        else:
            constraint_values = {key: getattr(constraint, key) for key in (
                'target', 'apply_target_transform', 'attribute_name', 'data_type', 'domain', 'sample_index')}
        constraint.target = obj
        constraint.apply_target_transform = True
        # SRF_Control stores a transform matrix at its attachment vertex. Sample
        # the first attachment index, which is the highest-weight triangle corner.
        constraint.attribute_name = 'SRF_surface_transform' 
        constraint.data_type = 'FLOAT4X4'
        constraint.domain = 'POINT'
        constraint.sample_index = item.index_1[0]
        driven = drive_control_transforms(node, armature, control)
        item.bone, item.surface_bone, item.armature = control.name, surface.name, armature
        failed = False
    except Exception:
        remove_control_drivers(driven)
        if constraint is not None:
            if constraint_values is None:
                armature.pose.bones[surface_name].constraints.remove(constraint)
            else:
                for key, value in constraint_values.items():
                    setattr(constraint, key, value)
        if bone_names:
            with edit_bones(context, armature) as bones:
                for name in reversed(bone_names):
                    bone = bones.get(name)
                    if bone is not None:
                        bones.remove(bone)
        if existing_control:
            with edit_bones(context, armature) as bones:
                bones[control_name].parent = bones.get(old_parent) if old_parent else None
            existing_control.custom_shape, existing_control.use_custom_shape_bone_size = old_shape
        if armature.type == 'ARMATURE':
            for collection in list(armature.data.collections_all):
                if collection not in old_collections:
                    armature.data.collections.remove(collection)
            for collection, (visible, solo) in old_collections.items():
                collection.is_visible, collection.is_solo = visible, solo
        item.bone, item.surface_bone, item.armature = old_references
        raise
    finally:
        if failed:
            if new_armature:
                settings.armature = previous_armature
                data = armature.data
                bpy.data.objects.remove(armature, do_unlink=True)
                bpy.data.armatures.remove(data)
            if old_widget is None and widget is not None:
                data = widget.data
                bpy.data.objects.remove(widget, do_unlink=True)
                bpy.data.meshes.remove(data)


# ─────────────────────────────────────────────────────────────────────────────
#  Find, edit and remove existing bones
# ─────────────────────────────────────────────────────────────────────────────

def control_rig(obj, item, node=None):
    """Prefer the item's rig and driver targets over the scene's current choice."""
    from ..nodes.controller_nodes import find_controller_node
    rigs = [item.armature] if item.armature else []
    node = node or find_controller_node(obj, item)
    if node and node.id_data.animation_data:
        for curve in node.id_data.animation_data.drivers:
            if curve.data_path.startswith(node.path_from_id() + '.'):
                for variable in curve.driver.variables:
                    rigs.extend(target.id for target in variable.targets
                                if isinstance(target.id, bpy.types.Object) and target.id.type == 'ARMATURE')
    rigs.extend(scene.SRF_Free_Properties.armature for scene in obj.users_scene)
    for rig in rigs:
        if rig and rig.type == 'ARMATURE':
            if any(rig.name in scene.objects for scene in obj.users_scene):
                return rig
    return None


def control_pair(obj, item, node=None):
    """Return the owning armature, control pose bone and surface pose bone."""
    rig = control_rig(obj, item, node)
    if rig is None:
        return None, None, None
    control = rig.pose.bones.get(item.bone) if item.bone else None
    surface = rig.pose.bones.get(item.surface_bone) if item.surface_bone else None
    if surface is None and control:
        surface = control.parent
    return rig, control, surface


@contextmanager
def edit_bones(context, rig):
    """Temporarily enter Edit Mode, preserving object selection and visibility."""
    if (not rig.is_editable or not rig.data.is_editable or rig.mode != 'OBJECT'
            or rig.name not in context.view_layer.objects):
        raise ValueError('The controller armature must be editable and in Object Mode in this view layer')
    active = context.view_layer.objects.active
    selected = [obj for obj in context.view_layer.objects if obj.select_get()]
    hidden, viewport = rig.hide_get(), rig.hide_viewport
    try:
        for obj in selected:
            obj.select_set(False)
        rig.hide_viewport = False
        rig.hide_set(False)
        rig.select_set(True)
        context.view_layer.objects.active = rig
        # bpy.ops uses the active object and current selection. Prepare both
        # explicitly; finally restores them even when the caller raises.
        bpy.ops.object.mode_set(mode='EDIT')
        yield rig.data.edit_bones
    finally:
        if rig.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        rig.select_set(False)
        rig.hide_set(hidden)
        rig.hide_viewport = viewport
        for obj in selected:
            obj.select_set(True)
        context.view_layer.objects.active = active


@contextmanager
def update_control(context, obj, item, operation):
    """Move the surface attachment after placement edits without resetting pose."""
    if operation != 'PLACEMENT':
        yield
        return
    rig, control, surface = control_pair(obj, item)
    constraint = None
    if surface is not None:
        for candidate in surface.constraints:
            if (candidate.type == 'GEOMETRY_ATTRIBUTE' and candidate.target == obj
                    and candidate.attribute_name == 'SRF_surface_transform'):
                constraint = candidate
                break
    if control is None or constraint is None:
        raise ValueError('Repair the control bones before adjusting this controller')
    if not rig.is_editable or not rig.data.is_editable or rig.mode != 'OBJECT':
        raise ValueError('The controller armature must be editable and in Object Mode')
    old_index = constraint.sample_index
    try:
        constraint.sample_index = item.index_1[0]
        yield
    except Exception:
        constraint.sample_index = old_index
        raise


def removable_bones(context, obj, item):
    """Plan removal without deleting bones used by another item or custom children."""
    rig, control, surface = control_pair(obj, item)
    if rig is None:
        return None, []
    other_items = []
    for owner in bpy.data.objects:
        for other in getattr(owner, 'SRF_Free_items', ()):
            if other != item and control_rig(owner, other) == rig:
                other_items.append(other)
    if control and any(other.bone == control.name for other in other_items):
        return None, []
    names = [control.name] if control else []
    if (surface and not any(other.surface_bone == surface.name for other in other_items)
            and all(child == control for child in surface.children)
            and (control is None or not control.children)
            and any(c.type == 'GEOMETRY_ATTRIBUTE' and c.target == obj for c in surface.constraints)):
        names.append(surface.name)
    if names:
        if (not rig.is_editable or not rig.data.is_editable or rig.mode != 'OBJECT'
                or rig.name not in context.view_layer.objects):
            raise ValueError('The controller armature must be editable and in Object Mode in this view layer')
        if rig.data.users > 1:
            raise ValueError('Make the controller armature data single-user before removing its bones')
    return rig, names


# ─────────────────────────────────────────────────────────────────────────────
#  Inspect transform inputs and drivers
# ─────────────────────────────────────────────────────────────────────────────

def driven_sockets(node):
    """Return Translation, Rotation and Scale in order, using None for missing inputs."""
    if node is None or node.node_tree is None:
        return [None, None, None]
    sockets = {}
    for socket in node.node_tree.interface.items_tree:
        if socket.item_type != 'SOCKET' or socket.in_out != 'INPUT':
            continue
        if socket.parent and socket.parent.name == 'Driven Transforms':
            # Socket names may repeat in different panels; identifiers uniquely
            # connect interface definitions to inputs on this node instance.
            sockets[socket.name] = node.inputs[socket.identifier]
    return [sockets.get(name) for name in ('Translation', 'Rotation', 'Scale')]


def valid_drivers(animation, sockets, rig, control):
    """Check that all nine input components read the expected local bone channels."""
    for socket, property_name in zip(sockets, ('location', 'rotation_euler', 'scale')):
        if socket is None:
            return False
        for index in range(3):
            curve = animation.drivers.find(socket.path_from_id('default_value'), index=index)
            expected = f'{control.path_from_id(property_name)}[{index}]'
            if curve is None:
                return False
            matches = False
            for variable in curve.driver.variables:
                for target in variable.targets:
                    if target.id == rig and target.data_path == expected:
                        matches = True
                        break
                if matches:
                    break
            if not matches:
                return False
    return True
