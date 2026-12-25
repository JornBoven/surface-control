"""Draw surface markers, radius and twist placement gizmos."""

import math

import bmesh
import bpy
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector

from .placement_data import WORLD_AXES


# ─────────────────────────────────────────────────────────────────────────────
#  Preview colors and reusable shapes
# ─────────────────────────────────────────────────────────────────────────────

AXIS_COLORS = {
    'X': (199 / 255, 56 / 255, 77 / 255, 1.0),
    'Y': (100 / 255, 145 / 255, 34 / 255, 1.0),
    'Z': (46 / 255, 133 / 255, 231 / 255, 1.0),
}


def create_sphere_batch(shader, subdivisions=3):
    """Build the solid point marker once for the modal session."""
    mesh = bmesh.new()
    try:
        # BMesh is Blender's editable mesh API. This temporary mesh supplies
        # triangle coordinates for a GPU batch, then is explicitly freed.
        bmesh.ops.create_icosphere(mesh, subdivisions=subdivisions, radius=1.0)
        vertices = [vertex.co.copy() for vertex in mesh.verts]
        vertex_indices = {vertex: index for index, vertex in enumerate(mesh.verts)}
        triangles = [tuple(vertex_indices[vertex] for vertex in face.verts)
                     for face in mesh.faces]
    finally:
        mesh.free()
    return batch_for_shader(shader, 'TRIS', {'pos': vertices}, indices=triangles)


def create_circle_batch(shader, segments=64):
    """Build the dashed radius ring in the local XY plane."""
    coordinates = []
    for index in range(segments):
        first = index / segments * math.tau
        second = (index + 0.5) / segments * math.tau
        coordinates.append((math.cos(first), math.sin(first), 0.0))
        coordinates.append((math.cos(second), math.sin(second), 0.0))
    return batch_for_shader(shader, 'LINES', {'pos': coordinates})


def create_cone_batch(shader, segments=16):
    """Build the unit arrowhead mesh used to show the twist direction."""
    vertices = [(math.cos(index / segments * math.tau),
                 math.sin(index / segments * math.tau), -0.5)
                for index in range(segments)]
    vertices.extend(((0.0, 0.0, 0.5), (0.0, 0.0, -0.5)))
    tip_index = segments
    base_index = segments + 1
    triangles = []
    for index in range(segments):
        next_index = (index + 1) % segments
        triangles.append((index, next_index, tip_index))
        triangles.append((base_index, next_index, index))
    return batch_for_shader(shader, 'TRIS', {'pos': vertices}, indices=triangles)


def create_preview_batches(shader):
    """Upload reusable unit shapes to the GPU once per modal session."""
    return {
        'sphere': create_sphere_batch(shader),
        'circle': create_circle_batch(shader),
        'cone': create_cone_batch(shader),
    }


# ─────────────────────────────────────────────────────────────────────────────
#  View sizing and clipping
# ─────────────────────────────────────────────────────────────────────────────

def viewer_scale(context, location):
    """Scale preview markers with viewing distance to keep them readable."""
    region_data = context.region_data
    if region_data is None:
        return 1.0
    if region_data.is_perspective:
        view_origin = region_data.view_matrix.inverted().translation
        return max((location - view_origin).length * 0.003, 0.0001)
    return max(region_data.view_distance * 0.003, 0.0001)


def clipped_axis_line(region_data, anchor, direction):
    """Clip an infinite world line against the six homogeneous view planes."""
    matrix = region_data.perspective_matrix
    # Homogeneous coordinates use w=1 for positions and w=0 for directions.
    # Each clip plane requires w ± x/y/z >= 0 along point + t * delta.
    point = matrix @ Vector((*anchor, 1.0))
    delta = matrix @ Vector((*direction, 0.0))
    lower, upper = -math.inf, math.inf
    for component in range(3):
        for sign in (-1.0, 1.0):
            offset = point.w + sign * point[component]
            slope = delta.w + sign * delta[component]
            if abs(slope) < 1e-12:
                if offset < 0.0:
                    return None
                continue
            boundary = -offset / slope
            if slope > 0.0:
                lower = max(lower, boundary)
            else:
                upper = min(upper, boundary)
            if lower > upper:
                return None
    if not (math.isfinite(lower) and math.isfinite(upper)):
        return None
    return anchor + direction * lower, anchor + direction * upper


# ─────────────────────────────────────────────────────────────────────────────
#  Viewport drawing
# ─────────────────────────────────────────────────────────────────────────────

def draw_batch(shader, batch, transform, color):
    """Draw one unit shape with a transform, restoring the GPU matrix afterward."""
    shader.uniform_float('color', color)
    gpu.matrix.push()
    try:
        gpu.matrix.multiply_matrix(transform)
        batch.draw(shader)
    finally:
        gpu.matrix.pop()


def draw_preview(operator):
    """Draw this session only in its original viewport; preserve shared GPU state."""
    context = bpy.context
    session = operator.session
    if session.closed or context.region != session.region or context.region_data is None:
        return

    placement = operator.placement
    shader = operator.shader
    batches = operator.preview_batches
    color = placement.settings['color']
    previous_depth_test = gpu.state.depth_test_get()
    previous_line_width = gpu.state.line_width_get()
    shader.bind()

    try:
        if placement.hits and placement.radius > 0.0:
            anchor, normal = placement.anchor()
            # Matrix products apply right to left: scale the unit ring, rotate
            # its Z axis onto the surface normal, then move it to the anchor.
            transform = (Matrix.Translation(anchor)
                         @ normal.to_track_quat('Z', 'Y').to_matrix().to_4x4()
                         @ Matrix.Scale(placement.radius, 4))
            gpu.state.line_width_set(1.0)
            draw_batch(shader, batches['circle'], transform, (1.0, 0.6, 0.0, 1.0))

        if (placement.hits and placement.settings['uses_twist']
                and placement.projected_point is not None):
            start = placement.hits[0].position
            end = placement.projected_point
            direction = end - start
            if direction.length_squared > 1e-12:
                direction.normalize()
                cone_length = min(viewer_scale(context, end) * 4.0, placement.radius * 0.35)
                cone_radius = cone_length * 0.35
                cone_center = end - direction * cone_length * 0.5
                transform = (Matrix.Translation(cone_center)
                             @ direction.to_track_quat('Z', 'Y').to_matrix().to_4x4()
                             @ Matrix.Diagonal((cone_radius, cone_radius, cone_length, 1.0)))
                line = batch_for_shader(shader, 'LINES',
                                        {'pos': [start, end - direction * cone_length]})
                gpu.state.line_width_set(2.0)
                shader.uniform_float('color', (0.17, 0.56, 1.0, 1.0))
                line.draw(shader)
                draw_batch(shader, batches['cone'], transform, (0.17, 0.56, 1.0, 1.0))

        # The axis guide and point stay visible over scene geometry.
        gpu.state.depth_test_set('NONE')
        hits = list(placement.hits)
        if placement.hover is not None:
            hits.append(placement.hover)
        if placement.twist_axis is not None and placement.hits:
            anchor, _ = placement.anchor()
            endpoints = clipped_axis_line(context.region_data, anchor,
                                          WORLD_AXES[placement.twist_axis])
            if endpoints is not None:
                guide = batch_for_shader(shader, 'LINES', {'pos': endpoints})
                gpu.state.line_width_set(1.0)
                shader.uniform_float('color', AXIS_COLORS[placement.twist_axis])
                guide.draw(shader)

        for hit in hits:
            transform = (Matrix.Translation(hit.position)
                         @ Matrix.Scale(viewer_scale(context, hit.position), 4))
            draw_batch(shader, batches['sphere'], transform, color)
    finally:
        gpu.state.depth_test_set(previous_depth_test)
        gpu.state.line_width_set(previous_line_width)
