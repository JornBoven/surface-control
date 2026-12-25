"""Unique controller names and propagation to their associated resources."""
# ─────────────────────────────────────────────────────────────────────────────
#  Unique names
# ─────────────────────────────────────────────────────────────────────────────

def unique_item_name(base_name, items):
    """Return a Blender-style unique name for an item collection."""
    existing_names = {item.name for item in items}

    if base_name not in existing_names:
        return base_name

    number = 1
    while True:
        candidate = f"{base_name}.{number:03d}"
        if candidate not in existing_names:
            return candidate
        number += 1


# ─────────────────────────────────────────────────────────────────────────────
#  Propagate controller renames
# ─────────────────────────────────────────────────────────────────────────────

# Property updates can trigger other property updates. This transient guard
# prevents re-entering the same item's rename callback; it is not saved tracking.
_renaming = set()


def _rename_bone_driver_targets(rig, old, new):
    """Blender does not update all node-tree driver targets on bone rename."""
    import bpy
    # Escape quotes/backslashes in names before using them in an RNA data path.
    old_path = f'pose.bones["{bpy.utils.escape_identifier(old)}"]'
    new_path = f'pose.bones["{bpy.utils.escape_identifier(new)}"]'
    for owner in (*bpy.data.node_groups, *bpy.data.objects):
        animation = owner.animation_data
        if not animation or not owner.is_editable:
            continue
        for curve in animation.drivers:
            for variable in curve.driver.variables:
                for target in variable.targets:
                    target_obj = target.id
                    if not (isinstance(target_obj, bpy.types.Object) and target_obj.type == 'ARMATURE'
                            and target_obj.data == rig.data):
                        continue
                    if target.data_path.startswith(old_path):
                        target.data_path = new_path + target.data_path[len(old_path):]
                    if target.bone_target == old:
                        target.bone_target = new


def rename_item(item, context):
    """Propagate a UI name edit through owned data and recorded references."""
    import bpy
    from ..modifiers import CONTROLLERS_NAME
    from ..nodes.node_editing import private_tree, attribute_references, update_attribute_references
    from ..weight.vertex_groups import vertex_group_name
    from . import missing_data
    from .armature import control_pair, control_rig

    obj = item.id_data
    if not isinstance(obj, bpy.types.Object) or not obj.is_editable:
        return
    # id_data is the object that owns this PropertyGroup. as_pointer supplies a
    # stable identity for this callback invocation without relying on its name.
    token = (obj.as_pointer(), item.as_pointer())
    if token in _renaming:
        return
    _renaming.add(token)
    try:
        requested = item.name.strip() or item.type.capitalize()
        if requested == item.get('_srf_previous_name'):
            item['name'] = requested
            return
        modifier = obj.modifiers.get(CONTROLLERS_NAME)
        if modifier is not None and (modifier.type != 'NODES' or modifier.node_group is None):
            modifier = None
        node = modifier.node_group.nodes.get(item.geonode) if modifier and item.geonode else None
        others = [other for other in obj.SRF_Free_items if other != item]
        if node:
            others += [other for other in node.id_data.nodes if other != node]
        new_name = unique_item_name(requested, others)
        # ID properties back this RNA string; this avoids recursive callbacks.
        item['name'] = new_name

        # Capture bone ownership before node names (and their driver paths) change.
        rig, control, surface = control_pair(obj, item, node)
        if node:
            tree = private_tree(obj, modifier)
            node = tree.nodes[item.geonode]
            old_node_name = node.name
            node.name = new_name
            new_name = node.name  # Blender may truncate or resolve a collision.
            item['name'] = new_name
            item.geonode = new_name
            if node.label:
                node.label = new_name
            frame = node.parent
            if frame and frame.type == 'FRAME':
                frame.name = f'{new_name}_Setup'
                frame.label = new_name
                from ..nodes.node_editing import inside_frame
                for child in tree.nodes:
                    if inside_frame(child, frame) and child != node and child.name.startswith(old_node_name + '_'):
                        child.name = new_name + child.name[len(old_node_name):]
            # An Action can contain separate slots for different owners. Each
            # slot's channelbag holds its curves and their display groups.
            if tree.animation_data and tree.animation_data.action:
                for slot in tree.animation_data.action.slots:
                    from bpy_extras.anim_utils import action_get_channelbag_for_slot
                    channelbag = action_get_channelbag_for_slot(tree.animation_data.action, slot)
                    if channelbag:
                        for group in channelbag.groups:
                            if group.name == old_node_name:
                                group.name = new_name

        # Follow renamed vertex groups without replacing custom connections.
        renamed_attributes = {}
        old = item.vertexgroup
        if old:
            resource = obj.vertex_groups.get(old)
            desired = vertex_group_name(obj, f'SRF_{new_name}', current=resource)
            if resource is not None:
                resource.name = desired
                desired = resource.name
            # Missing data stays missing; later repairs use the new name.
            for other in obj.SRF_Free_items:
                if other.vertexgroup == old:
                    other.vertexgroup = desired
            renamed_attributes[old] = desired

        if modifier and attribute_references(modifier.node_group, renamed_attributes):
            update_attribute_references(private_tree(obj, modifier), renamed_attributes)

        if rig and rig.is_editable and rig.data.is_editable:
            for property_name, bone, prefix in (('bone', control, 'SRF_Control_'),
                                        ('surface_bone', surface, 'SRF_Surface_')):
                old = getattr(item, property_name) or (bone.name if bone else '')
                if not old:
                    continue
                desired = prefix + new_name
                if bone:
                    bone.name = desired
                    desired = bone.name
                    _rename_bone_driver_targets(rig, old, desired)
                # Bone names are shared by all objects using this armature data.
                for owner in bpy.data.objects:
                    for other in getattr(owner, 'SRF_Free_items', ()):
                        if getattr(other, property_name) != old:
                            continue
                        other_rig = control_rig(owner, other)
                        if other == item or (other_rig and other_rig.data == rig.data):
                            setattr(other, property_name, desired)
                setattr(item, property_name, desired)
        item['_srf_previous_name'] = new_name
    finally:
        _renaming.discard(token)
        missing_data.find_missing(obj)
