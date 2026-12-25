"""Measure distance along a triangulated surface using the heat method.

Heat spreads from the attachment point over connected triangles. Its gradient
gives a direction field; a second linear solve turns that field into distances.
All calculations use NumPy arrays, without constructing a dense matrix or
requiring a separate sparse-matrix library.
"""

import math
import numpy as np


# ─────────────────────────────────────────────────────────────────────────────
#  Iterative linear solver
# ─────────────────────────────────────────────────────────────────────────────

def _solve_pcg(apply, rhs, diagonal, *, tolerance=1e-11, max_iterations=4000):
    """Solve A @ solution = rhs for a symmetric positive-definite matrix A.

    The @ operator is matrix multiplication (or a dot product for two vectors).
    apply(vector) computes A @ vector without storing A. Dividing the residual
    by A's diagonal is a simple preconditioner: it balances differently scaled
    equations so conjugate gradients usually converges in fewer iterations.
    """
    if np.any(diagonal <= 0) or not np.all(np.isfinite(diagonal)):
        raise ValueError("Geodesic solve requires positive vertex areas and a valid surface")
    solution = np.zeros_like(rhs)
    if not np.any(rhs):
        return solution
    # Normalize before dot products so tiny right-hand sides do not underflow.
    rhs_scale = np.max(np.abs(rhs))
    rhs = rhs / rhs_scale
    residual = rhs.copy()
    residual_limit = tolerance * np.linalg.norm(rhs)
    preconditioned_residual = residual / diagonal
    direction = preconditioned_residual.copy()
    residual_product = float(residual @ preconditioned_residual)
    for _ in range(max_iterations):
        product = apply(direction)
        curvature = float(direction @ product)
        if not math.isfinite(curvature) or curvature <= 0:
            raise RuntimeError("Geodesic solver could not find a stable search direction")
        step = residual_product / curvature
        solution += step * direction
        residual -= step * product
        if np.linalg.norm(residual) <= residual_limit:
            # Check the actual equation, not only the recursively updated residual.
            actual_residual = rhs - apply(solution)
            if np.linalg.norm(actual_residual) <= residual_limit:
                return solution * rhs_scale
            residual = actual_residual
            preconditioned_residual = residual / diagonal
            direction = preconditioned_residual.copy()
            residual_product = float(residual @ preconditioned_residual)
            continue
        preconditioned_residual = residual / diagonal
        next_residual_product = float(residual @ preconditioned_residual)
        if not math.isfinite(next_residual_product) or next_residual_product <= 0:
            raise RuntimeError("Geodesic solver lost numerical precision before convergence")
        direction = preconditioned_residual + (next_residual_product / residual_product) * direction
        residual_product = next_residual_product
    raise RuntimeError("Geodesic solver did not converge within the iteration limit")


# ─────────────────────────────────────────────────────────────────────────────
#  Surface distances
# ─────────────────────────────────────────────────────────────────────────────

def calculate_geodesic_distances(positions, triangles, source_indices, source_weights):
    """Full heat method using NumPy only; return distances in position units.

    The source is a barycentric point on one triangle (or a single vertex).
    Unreachable vertices, including loose vertices, receive infinity. Signed
    cotangent weights retain the triangle-based finite-element discretization;
    open mesh boundaries use the natural zero-flux condition (Neumann boundary).
    """
    positions = np.asarray(positions, dtype=np.float64)
    triangles = np.asarray(triangles, dtype=np.int64)
    source_vertex_indices = np.asarray(source_indices, dtype=np.int64)
    barycentric_weights = np.asarray(source_weights, dtype=np.float64)
    if (positions.ndim != 2 or positions.shape[1] != 3 or
            triangles.ndim != 2 or triangles.shape[1] != 3 or not len(triangles)):
        raise ValueError("Geodesic distances require a triangulated surface")
    vertex_count = len(positions)
    if (not np.all(np.isfinite(positions)) or np.any(triangles < 0) or
            np.any(triangles >= vertex_count)):
        raise ValueError("Invalid surface coordinates or triangle indices")
    if (source_vertex_indices.ndim != 1 or not len(source_vertex_indices) or
            barycentric_weights.shape != source_vertex_indices.shape or
            np.any(source_vertex_indices < 0) or np.any(source_vertex_indices >= vertex_count) or
            not np.all(np.isfinite(barycentric_weights)) or np.any(barycentric_weights < 0) or
            not np.isclose(barycentric_weights.sum(), 1.0)):
        raise ValueError("Invalid source vertex indices or barycentric weights")
    barycentric_weights = barycentric_weights / barycentric_weights.sum()

    # Keep only the connected island containing the source. The final result
    # leaves all other islands at infinity, so they receive no surface weights.
    triangle_edges = np.concatenate((triangles[:, [0, 1]],
                                     triangles[:, [1, 2]],
                                     triangles[:, [2, 0]]))
    # Sorting each endpoint pair makes an edge independent of its direction.
    edges = np.unique(np.sort(triangle_edges, axis=1), axis=0)
    parent = list(range(vertex_count))

    def root(vertex):
        """Find an island's representative using union-find with path compression."""
        while parent[vertex] != vertex:
            parent[vertex] = parent[parent[vertex]]
            vertex = parent[vertex]
        return vertex

    for first_root, second_root in edges:
        first_root, second_root = root(int(first_root)), root(int(second_root))
        if first_root != second_root:
            parent[second_root] = first_root
    source_root = root(int(source_vertex_indices[barycentric_weights > 0][0]))
    if any(root(int(index)) != source_root for index in source_vertex_indices[barycentric_weights > 0]):
        raise ValueError("One source point cannot span disconnected mesh islands")
    in_source_component = np.array([root(index) == source_root for index in range(vertex_count)])
    component_indices = np.flatnonzero(in_source_component)
    component_index = np.full(vertex_count, -1, dtype=np.int64)
    component_index[in_source_component] = np.arange(len(component_indices))
    faces = component_index[triangles[np.all(in_source_component[triangles], axis=1)]]
    if not len(faces):
        raise ValueError("The source must lie on a surface, not a loose vertex")
    vertices = positions[in_source_component].copy()
    # Work at a consistent scale; restore world units after solving.
    vertices -= vertices.mean(axis=0)
    scale = np.linalg.norm(np.ptp(vertices, axis=0))
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("The surface has zero extent")
    vertices /= scale
    triangle_positions = vertices[faces]
    triangle_normals = np.cross(
        triangle_positions[:, 1] - triangle_positions[:, 0],
        triangle_positions[:, 2] - triangle_positions[:, 0])
    double_areas = np.linalg.norm(triangle_normals, axis=1)
    if np.any(double_areas <= np.finfo(float).tiny) or not np.all(np.isfinite(double_areas)):
        raise ValueError("The source mesh contains zero-area triangles")
    component_vertex_count = len(vertices)
    # Each corner receives one third of its triangle's area. bincount sums
    # contributions with the same vertex index; ravel flattens the corner array.
    vertex_areas = np.bincount(faces.ravel(), np.repeat(double_areas / 6, 3), minlength=component_vertex_count)
    opposite_edges = []
    corner_weights = []
    for corner in range(3):
        next_corner = (corner + 1) % 3
        last_corner = (corner + 2) % 3
        opposite_edges.append(faces[:, [next_corner, last_corner]])
        first_side = triangle_positions[:, next_corner] - triangle_positions[:, corner]
        second_side = triangle_positions[:, last_corner] - triangle_positions[:, corner]
        # einsum computes one dot product per triangle. Dividing by twice the
        # cross-product length gives half the cotangent of this corner's angle.
        corner_weights.append(np.einsum('ij,ij->i', first_side, second_side) / (2 * double_areas))
    raw_edges = np.concatenate(opposite_edges)
    raw_weights = np.concatenate(corner_weights)
    edges, inverse = np.unique(np.sort(raw_edges, axis=1), axis=0, return_inverse=True)
    cotangent_weights = np.bincount(inverse, weights=raw_weights)
    # bincount and repeated gathers otherwise copy strided columns on every
    # iteration. Keep the endpoint arrays contiguous throughout both solves.
    edge_starts, edge_ends = (np.ascontiguousarray(column) for column in edges.T)
    diagonal = (np.bincount(edge_starts, weights=cotangent_weights, minlength=component_vertex_count) +
                np.bincount(edge_ends, weights=cotangent_weights, minlength=component_vertex_count))

    def stiffness(values):
        """Apply the cotangent Laplacian by summing flux at each edge endpoint."""
        flux = cotangent_weights * (values[edge_starts] - values[edge_ends])
        return (np.bincount(edge_starts, weights=flux, minlength=component_vertex_count) -
                np.bincount(edge_ends, weights=flux, minlength=component_vertex_count))

    local_source_indices = component_index[source_vertex_indices[barycentric_weights > 0]]
    source_barycentric_weights = barycentric_weights[barycentric_weights > 0]
    delta = np.bincount(local_source_indices, weights=source_barycentric_weights, minlength=component_vertex_count)
    mean_edge_length = np.linalg.norm(vertices[edge_starts] - vertices[edge_ends], axis=1).mean()
    heat_time = mean_edge_length * mean_edge_length  # Paper recommendation: m = 1, t = m h².

    heat_diagonal = vertex_areas + heat_time * diagonal
    absolute_heat_weights = heat_time * np.abs(cotangent_weights)
    # Group directed neighbours by vertex once. The heat refinement repeatedly
    # multiplies this same sparse matrix; reduceat then sums each contiguous row
    # without scattering contributions into two fresh bincount arrays.
    heat_rows = np.concatenate((edge_starts, edge_ends))
    order = np.argsort(heat_rows, kind='stable')
    heat_columns = np.concatenate((edge_ends, edge_starts))[order]
    heat_coefficients = np.tile(heat_time * cotangent_weights, 2)[order]
    heat_offsets = np.r_[0, np.cumsum(np.bincount(heat_rows))[:-1]]
    absolute_heat_coefficients = np.abs(heat_coefficients)

    def heat_converged(values, residual):
        """Check relative equation error at every vertex, including distant ones."""
        # Componentwise backward error protects normalized gradients in the
        # exponentially small heat tail. A global residual alone is insufficient.
        absolute = np.abs(values)
        local_scale = delta + heat_diagonal * absolute + np.add.reduceat(
            absolute_heat_coefficients * absolute[heat_columns], heat_offsets)
        return np.all(np.abs(residual) <= 1e-8 * local_scale)

    def heat_operator(values):
        """Apply the implicit heat-step matrix: vertex area plus time × stiffness."""
        return heat_diagonal * values - np.add.reduceat(
            heat_coefficients * values[heat_columns], heat_offsets)

    heat = _solve_pcg(heat_operator, delta, heat_diagonal)
    # PCG's recursive residual can vanish while small distant heat values still
    # need correction. Refine with actual, local residuals instead of continuing
    # PCG into underflow. Damping bounds the Jacobi spectrum even with signed cotangents.
    off_diagonal_sum = (
        np.bincount(edge_starts, weights=absolute_heat_weights, minlength=component_vertex_count) +
        np.bincount(edge_ends, weights=absolute_heat_weights, minlength=component_vertex_count))
    relaxation = min(1.0, 1.8 / np.max(1 + off_diagonal_sum / heat_diagonal))
    refinement_step = relaxation / heat_diagonal
    for iteration in range(10000):
        residual = delta - heat_operator(heat)
        # The componentwise check costs two additional edge sweeps. Check in
        # batches, still using the same tolerance and an actual residual, and
        # always check the last allowed iteration before reporting failure.
        if (iteration % 16 == 0 or iteration == 9999) and heat_converged(heat, residual):
            break
        heat += refinement_step * residual
    else:
        raise RuntimeError("Geodesic heat refinement did not converge within the iteration limit")
    # A barycentric basis function is 1 at one corner and 0 at the others.
    # Its gradient is constant across the triangle. Shape: (faces, corners, xyz).
    corner_gradients = []
    for corner in range(3):
        opposite_edge = (triangle_positions[:, (corner + 2) % 3]
                         - triangle_positions[:, (corner + 1) % 3])
        corner_gradients.append(np.cross(triangle_normals, opposite_edge))
    # None inserts size-one axes so NumPy broadcasts each face's area across
    # all three corners and all three coordinate components.
    gradients = np.stack(corner_gradients, axis=1) / double_areas[:, None, None] ** 2
    # Sum the three corner gradients weighted by their heat values. Negating
    # points away from the source, where heat is lower.
    flow = -np.einsum('fi,fij->fj', heat[faces], gradients)
    # Scaling first avoids underflow when heat is very small far from the source.
    magnitude = np.max(np.abs(flow), axis=1)
    np.divide(flow, magnitude[:, None], out=flow, where=magnitude[:, None] > 0)
    lengths = np.linalg.norm(flow, axis=1)
    np.divide(flow, lengths[:, None], out=flow, where=lengths[:, None] > 0)
    # Integrate the direction field against each basis gradient, then accumulate
    # the corner contributions at vertices for the Poisson right-hand side.
    divergence = np.bincount(
        faces.ravel(),
        weights=(np.einsum('fij,fj->fi', gradients, flow) * (double_areas / 2)[:, None]).ravel(),
        minlength=component_vertex_count)

    # Distance is defined up to an additive constant. Pin one source vertex to
    # zero by eliminating its row AND column; this keeps the matrix symmetric.
    free_vertices = np.arange(component_vertex_count) != local_source_indices[0]

    def poisson(values):
        """Apply stiffness to the unpinned vertices, keeping the anchor at zero."""
        full_values = np.zeros(component_vertex_count)
        full_values[free_vertices] = values
        return stiffness(full_values)[free_vertices]

    distances = np.zeros(component_vertex_count)
    distances[free_vertices] = _solve_pcg(poisson, divergence[free_vertices], diagonal[free_vertices])
    distances -= source_barycentric_weights @ distances[local_source_indices]
    if not np.all(np.isfinite(distances)):
        raise RuntimeError("Geodesic solve produced non-finite distances")
    result = np.full(vertex_count, np.inf)
    result[component_indices] = np.maximum(distances, 0) * scale
    return result
