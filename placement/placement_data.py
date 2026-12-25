"""Temporary placement values and calculations. No Blender records are changed here."""

from dataclasses import dataclass, field, replace
import math

from mathutils import Matrix, Vector

from ..controller_types import PLACEMENT_SETTINGS


# ─────────────────────────────────────────────────────────────────────────────
#  World-space twist calculations
# ─────────────────────────────────────────────────────────────────────────────

WORLD_AXES = {
    'X': Vector((1.0, 0.0, 0.0)),
    'Y': Vector((0.0, 1.0, 0.0)),
    'Z': Vector((0.0, 0.0, 1.0)),
}


def projected_axis_direction(normal, axis_name):
    """Project a positive world axis onto the surface tangent plane."""
    if normal.length_squared < 1e-12:
        return None
    normal = normal.normalized()
    axis = WORLD_AXES[axis_name]
    # Subtract the component perpendicular to the surface. An axis parallel to
    # the normal leaves no usable direction, so the caller keeps the previous lock.
    direction = axis - normal * axis.dot(normal)
    return direction.normalized() if direction.length_squared > 1e-10 else None


def twist_from_direction(normal, direction):
    """Measure a signed angle in the preview's world-space tangent plane."""
    # to_track_quat aligns local Z with the normal, using Y to resolve roll.
    reference = normal.to_track_quat('Z', 'Y').to_matrix() @ WORLD_AXES['X']
    return math.atan2(normal.dot(reference.cross(direction)), reference.dot(direction))


# ─────────────────────────────────────────────────────────────────────────────
#  Placement state and stage changes
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class Placement:
    """Temporary values for the two-stage placement interaction.

    operation is the requested action (ADD, PLACEMENT or RADIUS); stage is the
    current interaction phase. dataclass creates the initializer for these
    fields. Nothing here writes to the saved Blender controller record.
    """
    controller_type: str = 'CONTROLLER'
    operation: str = 'ADD'
    stage: str = 'PLACEMENT'
    # A factory gives each placement its own list, rather than a shared default.
    hits: list = field(default_factory=list)
    hover: object = None
    radius: float = 0.0
    twist: float = 0.0
    direction: object = None
    projected_point: object = None
    twist_axis: object = None
    axis_message: str = ''
    radius_edited: bool = False

    @property
    def settings(self):
        """Return the surface controller's placement limits and preview color."""
        return PLACEMENT_SETTINGS[self.controller_type]

    def validate(self):
        """Check confirmed values once, before saving or repairing a controller."""
        if self.controller_type != 'CONTROLLER':
            raise ValueError("Surface Control supports surface controllers only")
        if len(self.hits) != 1:
            raise ValueError("The controller needs one valid surface attachment")
        # Placement-only edits keep the existing radius and painted weights.
        if self.operation != 'PLACEMENT':
            if not math.isfinite(self.radius) or self.radius <= 0:
                raise ValueError("Controller radius must be a finite positive number")

    def anchor(self):
        """Use the saved hit's position and face normal."""
        return self.hits[0].position, self.hits[0].normal

    def add_point(self):
        """Save the hover hit and report whether a point was accepted."""
        if self.hover is None:
            return False
        # replace creates a new dataclass record. Vector copies prevent later
        # hover updates from moving a point the user already placed.
        self.hits = [replace(self.hover, position=self.hover.position.copy(),
                             normal=self.hover.normal.copy())]
        self.hover = None
        return True

    def advance(self):
        """Advance to radius editing, or return True when ready to save."""
        if self.stage == 'PLACEMENT':
            if len(self.hits) != 1:
                return False
            if self.operation == 'PLACEMENT':
                return True
            self.stage = 'RADIUS'
            self.hover = None
            return False
        return self.radius > 0.0

    def set_radius(self, point):
        """Measure in the clicked face's world-space plane; convert only on commit."""
        anchor, normal = self.anchor()
        direction = point - anchor
        self.radius = direction.length
        self.projected_point = point
        self.radius_edited = True
        if direction.length_squared < 1e-12:
            return
        if self.settings['uses_twist']:
            direction.normalize()
            if self.twist_axis is not None:
                direction = projected_axis_direction(normal, self.twist_axis)
                if direction is None:
                    return
                self.projected_point = anchor + direction * self.radius
            self.direction = direction
            self.twist = twist_from_direction(normal, direction)

    def toggle_twist_axis(self, axis):
        """Toggle an axis lock without changing the radius; reject unusable axes."""
        self.axis_message = ''
        if self.twist_axis == axis:
            self.twist_axis = None
        else:
            anchor, normal = self.anchor()
            direction = projected_axis_direction(normal, axis)
            if direction is None:
                self.axis_message = f"{axis}: parallel to surface normal; choose another axis"
                return False
            self.twist_axis = axis
            self.direction = direction
            self.twist = twist_from_direction(normal, direction)
            self.projected_point = anchor + direction * self.radius
            self.radius_edited = True
        return True

    def world_twist_direction(self):
        """Convert the preview twist to a direction for saving on the surface."""
        normal = self.hits[0].normal
        reference = normal.to_track_quat('Z', 'Y').to_matrix().col[0]
        return Matrix.Rotation(self.twist, 3, normal) @ reference


