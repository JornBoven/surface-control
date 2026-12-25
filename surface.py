"""A copied surface for raycasting and restoring saved triangle attachments."""

from dataclasses import dataclass
import math

from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree


# ─────────────────────────────────────────────────────────────────────────────
#  Attachment data
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class SurfaceHit:
    """A world-space hit, optionally attached to three weighted mesh vertices.

    Barycentric weights say how much each triangle vertex contributes to the
    point. They sum to 1, so the attachment follows the triangle as it deforms.
    """
    position: Vector
    normal: Vector
    indices: tuple = ()
    weights: tuple = ()
    polygon_index: int = -1


# ─────────────────────────────────────────────────────────────────────────────
#  Evaluated surface snapshot
# ─────────────────────────────────────────────────────────────────────────────

class Surface:
    """A detached snapshot of the evaluated mesh for placement and weight solving.

    Callers filter modifiers before constructing this object. Coordinates used
    for distances are in world space; vertex normals remain in object space
    because the controller node groups use them to define saved twist angles.
    """

    def __init__(self, context, obj):
        # evaluated_get includes the effects of currently enabled modifiers.
        # to_mesh borrows temporary Blender data, so copy it before to_mesh_clear.
        evaluated = obj.evaluated_get(context.evaluated_depsgraph_get())
        try:
            mesh = evaluated.to_mesh()
            mesh.calc_loop_triangles()
            self.matrix = evaluated.matrix_world.copy()
            self.inverse = self.matrix.inverted()
            self.normals = [vertex.normal.copy() for vertex in mesh.vertices]
            self.positions = [self.matrix @ vertex.co for vertex in mesh.vertices]
            self.triangles = [tuple(triangle.vertices) for triangle in mesh.loop_triangles]
            self.polygons = [triangle.polygon_index for triangle in mesh.loop_triangles]
            # Normals need the inverse transpose, rather than the position
            # transform, to stay perpendicular under nonuniform object scale.
            normal_matrix = self.inverse.transposed().to_3x3()
            self.face_normals = [(normal_matrix @ polygon.normal).normalized() for polygon in mesh.polygons]
            if not self.triangles:
                raise ValueError("The mesh needs faces for surface placement")
            # A frozenset identifies a triangle independently of corner order.
            self.triangle_faces = {
                frozenset(triangle): polygon
                for triangle, polygon in zip(self.triangles, self.polygons)
            }
        finally:
            evaluated.to_mesh_clear()
        # A bounding-volume hierarchy accelerates ray and nearest-point queries.
        self.bvh = BVHTree.FromPolygons(self.positions, self.triangles, all_triangles=True)

    def attachment(self, indices, weights):
        """Resolve saved barycentric coordinates on the current surface."""
        indices, weights = tuple(indices), tuple(weights)
        if (len(indices) != 3 or len(weights) != 3
                or frozenset(indices) not in self.triangle_faces
                or any(not math.isfinite(weight) or weight < 0 for weight in weights)
                or abs(sum(weights) - 1.0) > 1e-4):
            raise ValueError("The saved attachment is invalid; adjust placement first")
        position = Vector()
        for vertex_index, weight in zip(indices, weights):
            position += self.positions[vertex_index] * weight
        polygon = self.triangle_faces[frozenset(indices)]
        normal = self.face_normals[polygon]
        if normal.length_squared < 1e-12:
            raise ValueError("The attachment has no usable surface normal")
        return SurfaceHit(position, normal.copy(), indices, weights, polygon)

    def raycast(self, origin, direction):
        """Return an attached world-space hit, or None when the ray misses."""
        position, normal, face, distance = self.bvh.ray_cast(origin, direction)
        if face is None:
            return None
        hit = SurfaceHit(position, self.face_normals[self.polygons[face]].copy(),
                         polygon_index=self.polygons[face])
        return self.attach_hit(hit)

    def attach_hit(self, hit):
        """Resolve the clicked polygon at confirmation, preserving the preview's hit."""
        candidates = [triangle for triangle, polygon in zip(self.triangles, self.polygons)
                      if hit.polygon_index < 0 or polygon == hit.polygon_index]
        if not candidates:
            raise ValueError("The hit face changed; place the controller again")
        tree = BVHTree.FromPolygons(self.positions, candidates, all_triangles=True)
        position, normal, face, distance = tree.find_nearest(hit.position)
        if face is None:
            raise ValueError("Could not attach the controller to a surface triangle")
        indices = candidates[face]
        # Solve the two edge coefficients of the nearest point. Keeping the
        # clicked position/normal below preserves the original preview behavior.
        a, b, c = (self.positions[index] for index in indices)
        ab, ac, ap = b - a, c - a, position - a
        denominator = ab.dot(ab) * ac.dot(ac) - ab.dot(ac) ** 2
        if denominator <= 0:
            raise ValueError("The source triangle has zero area")
        v = (ac.dot(ac) * ap.dot(ab) - ab.dot(ac) * ap.dot(ac)) / denominator
        w = (ab.dot(ab) * ap.dot(ac) - ab.dot(ac) * ap.dot(ab)) / denominator
        weights = [max(0.0, min(1.0, value)) for value in (1 - v - w, v, w)]
        total = sum(weights)
        # The node groups use the highest-weight vertex as the normal reference.
        pairs = sorted(zip(indices, weights), key=lambda pair: -pair[1])
        sorted_indices = tuple(index for index, weight in pairs)
        normalized_weights = tuple(weight / total for index, weight in pairs)
        return SurfaceHit(hit.position.copy(), hit.normal.copy(), sorted_indices,
                          normalized_weights, hit.polygon_index)

    def tangent_reference(self, hit):
        """Find the object-space normal and zero-twist direction used by the nodes."""
        normal = self.normals[hit.indices[0]].normalized()
        origin = Vector()
        for vertex_index, weight in zip(hit.indices, hit.weights):
            origin += self.positions[vertex_index] * weight
        reference = self.inverse.to_3x3() @ (self.positions[hit.indices[1]] - origin)
        # Remove the normal component to project the edge into the tangent plane.
        reference -= normal * reference.dot(normal)
        if reference.length_squared < 1e-12:
            raise ValueError("The attachment has no usable tangent for twist; choose another point")
        return normal, reference.normalized()

    def twist_angle(self, hit, world_direction):
        """Use the same local tangent reference as the controller node groups."""
        normal, reference = self.tangent_reference(hit)
        direction = self.inverse.to_3x3() @ world_direction
        direction -= normal * direction.dot(normal)
        if direction.length_squared < 1e-12:
            raise ValueError("The twist direction must lie along the surface")
        # atan2 uses signed sine/cosine terms, retaining the rotation direction.
        return math.atan2(normal.dot(reference.cross(direction)), reference.dot(direction))

    def twist_direction(self, hit, angle):
        """Convert a saved object-space twist angle into a world-space direction."""
        normal, reference = self.tangent_reference(hit)
        direction = Matrix.Rotation(angle, 3, normal) @ reference
        return (self.matrix.to_3x3() @ direction).normalized()
