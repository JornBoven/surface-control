"""Lightweight reference checks and explicit repairs for Surface Control items."""

from functools import wraps

from ..modifiers import CONTROLLERS_NAME, geometry_endpoints
from ..nodes.controller_nodes import find_controller_node, repair_controller_modifier, valid_controller_node
from .armature import control_pair, driven_sockets, valid_drivers


# ─────────────────────────────────────────────────────────────────────────────
#  User-facing repair labels
# ─────────────────────────────────────────────────────────────────────────────

LABELS = {
    'modifier': 'Controllers Modifier',
    'vertex_group': 'Weights',
    'weight_input': 'Weight Input',
    'node_group': 'Controller Node',
    'bone': 'Control Bones',
    'drivers': 'Transform Drivers',
}


# ─────────────────────────────────────────────────────────────────────────────
#  Read-only checks
# ─────────────────────────────────────────────────────────────────────────────

def item_issues(obj, item):
    """Return issue identifiers in the order they should be repaired.

    UI drawing calls this function, so it only reads references. It must not
    evaluate geometry, change records or register handlers.
    """
    issues = []
    modifier = obj.modifiers.get(CONTROLLERS_NAME)
    if (modifier is None or modifier.type != 'NODES' or modifier.node_group is None
            or None in geometry_endpoints(modifier.node_group)):
        issues.append('modifier')
    if not item.vertexgroup or item.vertexgroup not in obj.vertex_groups:
        issues.append('vertex_group')
    node = find_controller_node(obj, item)
    if not valid_controller_node(node, item):
        issues.append('node_group')
        return issues
    weight = node.inputs.get('Weight')
    if weight is None or not weight.is_linked:
        issues.append('weight_input')
    elif weight.links[0].from_node.bl_idname == 'GeometryNodeInputNamedAttribute':
        reader = weight.links[0].from_node
        name = reader.inputs['Name']
        if reader.data_type != 'FLOAT' or (not name.is_linked and name.default_value != item.vertexgroup):
            issues.append('weight_input')
    rig, control, surface = control_pair(obj, item, node)
    constraint = None
    if surface is not None:
        for candidate in surface.constraints:
            if (candidate.type == 'GEOMETRY_ATTRIBUTE' and candidate.target == obj
                    and candidate.attribute_name == 'SRF_surface_transform'
                    and candidate.sample_index == item.index_1[0]):
                constraint = candidate
                break
    if (control is None or surface is None or control.parent != surface
            or constraint is None or control.custom_shape is None):
        issues.append('bone')
    else:
        sockets = driven_sockets(node)
        animation = node.id_data.animation_data
        if animation is None or not valid_drivers(animation, sockets, rig, control):
            issues.append('drivers')
    return issues


# ─────────────────────────────────────────────────────────────────────────────
#  Explicit repairs and warning refresh
# ─────────────────────────────────────────────────────────────────────────────

def repair(context, obj, item, issue):
    """Dispatch an explicit repair to the module that owns that resource."""
    from .actions import repair_controller_resources
    from ..weight.vertex_groups import repair_weights

    if issue == 'modifier':
        repair_controller_modifier(obj)
    elif issue == 'vertex_group':
        repair_weights(context, obj, item)
    else:
        repair_controller_resources(context, obj, item, issue)


def find_missing(obj, *, update=True):
    """Return every item's missing data and cache its first warning for the UI."""
    if obj is None or obj.type != 'MESH' or not hasattr(obj, 'SRF_Free_items'):
        return {}
    result = {}
    for index, item in enumerate(obj.SRF_Free_items):
        issues = item_issues(obj, item)
        result[index] = issues
        first = issues[0] if issues else ''
        if update and obj.is_editable and item.missing != first:
            item.missing = first
    return result


def check_after(function):
    """Refresh warnings even when an operator cancels or reports an error."""
    # This decorator wraps an operator method without losing its name/docstring.
    # finally also runs when the operator raises or returns CANCELLED.
    @wraps(function)
    def checked(self, context, *args, **kwargs):
        try:
            return function(self, context, *args, **kwargs)
        finally:
            find_missing(getattr(context, 'active_object', None))
    return checked
