"""Convert viewport mouse coordinates into world-space surface hits."""

from bpy_extras import view3d_utils

from ..surface import SurfaceHit


# ─────────────────────────────────────────────────────────────────────────────
#  Mouse rays and surface picking
# ─────────────────────────────────────────────────────────────────────────────

def mouse_ray(context, coordinates):
    """Build a world-space ray from mouse coordinates relative to the 3D region."""
    # Blender handles both perspective and orthographic views in these helpers.
    origin = view3d_utils.region_2d_to_origin_3d(context.region, context.region_data, coordinates)
    direction = view3d_utils.region_2d_to_vector_3d(context.region, context.region_data, coordinates)
    return origin, direction.normalized()


def raycast_surface(context, coordinates, obj):
    """Return a world-space hit and face normal from Blender's evaluated mesh."""
    origin, direction = mouse_ray(context, coordinates)
    evaluated = obj.evaluated_get(context.evaluated_depsgraph_get())
    matrix = evaluated.matrix_world
    inverse = matrix.inverted_safe()
    local_direction = inverse.to_3x3() @ direction
    if local_direction.length_squared == 0:
        return None
    found, position, normal, polygon = evaluated.ray_cast(inverse @ origin, local_direction.normalized())
    if not found:
        return None
    world_position = matrix @ position
    # The inverse transpose keeps normals perpendicular under nonuniform scale.
    world_normal = (inverse.transposed().to_3x3() @ normal).normalized()
    return SurfaceHit(world_position, world_normal, polygon_index=polygon)


# ─────────────────────────────────────────────────────────────────────────────
#  Radius-plane intersection
# ─────────────────────────────────────────────────────────────────────────────

def project_to_plane(origin, direction, position, normal):
    """Intersect a forward ray with the radius plane; return None for a miss."""
    # A nearly parallel ray has no stable intersection. Negative distance would
    # put the intersection behind the viewer rather than under the cursor.
    alignment = direction.dot(normal)
    if abs(alignment) < 1e-6:
        return None
    distance = (position - origin).dot(normal) / alignment
    return origin + direction * distance if distance >= 0 else None
