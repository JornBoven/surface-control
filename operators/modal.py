"""Modal placement for new items and for either stage of an existing item."""

import bpy
import gpu

from ..controller_types import CONTROLLER_TYPES
from ..controllers.actions import active_item, save_controller
from ..surface import Surface
from ..placement.picking import mouse_ray, project_to_plane, raycast_surface
from ..placement.placement_data import Placement, twist_from_direction
from ..placement.preview import draw_preview, create_preview_batches
from ..placement.session import PlacementSession


# ─────────────────────────────────────────────────────────────────────────────
#  Constants
# ─────────────────────────────────────────────────────────────────────────────


NAVIGATION_EVENTS = {
    'MIDDLEMOUSE', 'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'WHEELINMOUSE', 'WHEELOUTMOUSE',
    'TRACKPADPAN', 'TRACKPADZOOM', 'NDOF_MOTION', 'HOME', 'END',
    'NUMPAD_0', 'NUMPAD_1', 'NUMPAD_2', 'NUMPAD_3', 'NUMPAD_4', 'NUMPAD_5',
    'NUMPAD_6', 'NUMPAD_7', 'NUMPAD_8', 'NUMPAD_9', 'NUMPAD_PERIOD',
    'NUMPAD_PLUS', 'NUMPAD_MINUS', 'NUMPAD_SLASH', 'NUMPAD_ASTERIX',
    'LEFT_SHIFT', 'RIGHT_SHIFT', 'LEFT_CTRL', 'RIGHT_CTRL', 'LEFT_ALT', 'RIGHT_ALT',
    'TIMER_REPORT', 'TIMERREGION',
}


# ─────────────────────────────────────────────────────────────────────────────
#  Modal operator
# ─────────────────────────────────────────────────────────────────────────────

class SRF_FREE_OT_modal(bpy.types.Operator):
    """Receive viewport events until placement is confirmed or cancelled.

    Placement holds the controller values being edited.
    PlacementSession manages temporary Blender changes and cleans them up afterward.
    Only advance_or_finish() calls save_controller(), after the requested stages
    are complete.
    """
    bl_idname = 'srf_free.modal'
    bl_label = 'Place Surface Controller'
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    controller_type: bpy.props.EnumProperty(
        name="Controller Type", items=CONTROLLER_TYPES, default='CONTROLLER')
    operation: bpy.props.EnumProperty(
        name="Operation",
        items=(('ADD', "Add", "Place a new controller and set its radius and twist"),
               ('PLACEMENT', "Adjust Placement", "Replace the selected controller's surface point"),
               ('RADIUS', "Adjust Radius and Twist", "Adjust the selected controller's radius and twist")),
        default='ADD')

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return (context.area is not None and context.area.type == 'VIEW_3D'
                and obj is not None and obj.type == 'MESH' and obj.is_editable
                and obj.mode == 'OBJECT')

    @classmethod
    def description(cls, context, properties):
        """Set the description of the operator based on operation."""
        if properties.operation == 'PLACEMENT':
            return "Replace the surface point; keep the current radius and twist"
        if properties.operation == 'RADIUS':
            return "Set radius and twist at the current surface attachment"
        label = next(label for identifier, label, description in CONTROLLER_TYPES
                     if identifier == properties.controller_type)
        return f"Place a new {label} item"

    # ─────────────────────────────────────────────────────────────────────────
    #  Start the session
    # ─────────────────────────────────────────────────────────────────────────

    def invoke(self, context, event):
        """Start from a button/menu and prepare the requested placement stage."""
        self.session = None
        self.target_obj = context.active_object
        # Keep the edit target for the whole session. ADD must not inherit the
        # selected controller, because it creates a new record on confirmation.
        self.target_item = None
        self.last_view = None
        region = context.region
        if region.type != 'WINDOW':
            region = next((candidate for candidate in context.area.regions
                           if candidate.type == 'WINDOW'), None)
        if region is None:
            return {'CANCELLED'}

        try:
            # Sidebar buttons need the viewport WINDOW region for mouse picking.
            # temp_override changes it only for this block and restores it on exit.
            with context.temp_override(region=region):
                if context.region_data is None:
                    raise ValueError("Start placement from the 3D View")
                controller_type = self.controller_type
                item = None
                if self.operation != 'ADD':
                    item = active_item(self.target_obj)
                    if item is None:
                        raise ValueError("No controller to edit")
                    self.target_item = item
                    controller_type = item.type
                self.placement = Placement(controller_type, self.operation)
                self.session = PlacementSession(context, self.target_obj)
                self.session.prepare_surface()
                if item is not None:
                    self.placement.radius = item.radius
                    self.placement.twist = item.twist
                if self.operation == 'RADIUS':
                    surface = Surface(context, self.target_obj)
                    if item.position_count != 1:
                        raise ValueError("This item needs a surface point; adjust placement first")
                    self.placement.hits = [surface.attachment(item.index_1, item.weights_1)]
                    self.placement.stage = 'RADIUS'
                    if self.placement.settings['uses_twist']:
                        anchor, normal = self.placement.anchor()
                        direction = surface.twist_direction(self.placement.hits[0], item.twist)
                        direction -= normal * direction.dot(normal)
                        if direction.length_squared > 1e-12:
                            direction.normalize()
                            self.placement.twist = twist_from_direction(normal, direction)
                            self.placement.direction = direction
                            self.placement.projected_point = anchor + direction * item.radius
                # Prepare the shader and batches
                self.shader = gpu.shader.from_builtin('UNIFORM_COLOR')
                self.preview_batches = create_preview_batches(self.shader)
                self.coordinates = (event.mouse_x - region.x, event.mouse_y - region.y)
                self.session.start_preview(draw_preview, self)
                self.refresh(context, resize=False)
                self.update_status(context)
                context.window_manager.modal_handler_add(self)
            return {'RUNNING_MODAL'}
        except Exception as error:
            self.report({'ERROR'}, str(error))
            return self.finish()

    # ─────────────────────────────────────────────────────────────────────────
    #  Refresh the preview
    # ─────────────────────────────────────────────────────────────────────────

    def view_signature(self, context):
        """Capture viewtransform changes so navigation can refresh even with a stationary cursor."""
        return (context.region.width, context.region.height,
                tuple(value for row in context.region_data.perspective_matrix for value in row))

    def update_cursor(self):
        """Hide the pointer only when a surface marker shows its current hit."""
        self.session.set_cursor_hidden(self.placement.stage == 'PLACEMENT'
                                       and self.placement.hover is not None)

    def refresh(self, context, resize=True):
        """Recompute the surface hit or radius-plane intersection under the mouse."""
        self.last_view = self.view_signature(context)
        x, y = self.coordinates
        if not (0 <= x < context.region.width and 0 <= y < context.region.height):
            self.placement.hover = None
            self.update_cursor()
            return
        if self.placement.stage == 'PLACEMENT':
            self.placement.hover = raycast_surface(context, self.coordinates, self.target_obj)
            self.update_cursor()
        elif resize:
            origin, direction = mouse_ray(context, self.coordinates)
            anchor, normal = self.placement.anchor()
            point = project_to_plane(origin, direction, anchor, normal)
            if point is not None:
                self.placement.set_radius(point)
        context.area.tag_redraw()

    # ─────────────────────────────────────────────────────────────────────────
    #  Handle viewport events
    # ─────────────────────────────────────────────────────────────────────────

    def modal(self, context, event):
        """Route events through the viewport captured when placement started."""
        if self.session.closed:
            return {'CANCELLED'}
        try:
            self.session.area.tag_redraw()
            with context.temp_override(area=self.session.area, region=self.session.region):
                return self.handle_event(context, event)
        except Exception as error:
            self.report({'ERROR'}, str(error))
            return self.finish()

    def handle_event(self, context, event):
        """Handle cancel, navigation, twist shortcuts and placement clicks."""
        if event.type == 'ESC':
            return self.finish()
        if event.type == 'RIGHTMOUSE':
            if event.value != 'PRESS' or event.is_repeat:
                return {'RUNNING_MODAL'}
            return self.finish()
        if event.type == 'TIMER':
            if self.view_signature(context) != self.last_view:
                self.refresh(context)
            return {'PASS_THROUGH'}
        if event.type in NAVIGATION_EVENTS or event.type.startswith('NDOF_'):
            return {'PASS_THROUGH'}
        if event.value == 'PRESS' and event.type in {'X', 'Y', 'Z'}:
            if (self.placement.stage == 'RADIUS' and self.placement.settings['uses_twist']
                    and not (event.is_repeat or event.ctrl or event.alt or event.oskey)):
                self.coordinates = (event.mouse_x - context.region.x, event.mouse_y - context.region.y)
                if self.placement.toggle_twist_axis(event.type):
                    self.refresh(context)
                self.update_status(context)
            return {'RUNNING_MODAL'}
        if event.type == 'MOUSEMOVE':
            self.coordinates = (event.mouse_x - context.region.x, event.mouse_y - context.region.y)
            self.refresh(context)
            return {'RUNNING_MODAL'}
        if event.value != 'PRESS' or event.is_repeat:
            return {'RUNNING_MODAL'}
        if event.type == 'LEFTMOUSE':
            self.coordinates = (event.mouse_x - context.region.x, event.mouse_y - context.region.y)
            x, y = self.coordinates
            if 0 <= x < context.region.width and 0 <= y < context.region.height:
                self.refresh(context)
                if self.placement.stage == 'PLACEMENT':
                    if self.placement.add_point():
                        return self.advance_or_finish(context)
                    self.update_cursor()
                    self.update_status(context)
                else:
                    return self.advance_or_finish(context)
        elif event.type in {'RET', 'NUMPAD_ENTER'}:
            self.refresh(context)
            return self.advance_or_finish(context)
        return {'RUNNING_MODAL'}

    # ─────────────────────────────────────────────────────────────────────────
    #  Confirm and clean up
    # ─────────────────────────────────────────────────────────────────────────

    def advance_or_finish(self, context):
        """Move to the next stage, or save and close a completed interaction."""
        if self.placement.advance():
            save_controller(context, self.target_obj, self.placement, self.target_item)
            return self.finish(confirmed=True)
        self.update_cursor()
        self.update_status(context)
        return {'RUNNING_MODAL'}

    def update_status(self, context):
        """Show instructions for the current placement or radius stage."""
        placement = self.placement
        if placement.stage == 'PLACEMENT':
            stage = "LMB: Set position"
        else:
            stage = "Move mouse: Radius and twist"
            stage += f" | X/Y/Z: Lock twist ({placement.twist_axis or 'Free'})"
            stage += " | LMB/Enter: Confirm"
        message = f"{stage} | MMB: Navigate | Esc/RMB: Cancel"
        if placement.axis_message:
            message += f" | {placement.axis_message}"
        context.workspace.status_text_set(message)

    def finish(self, confirmed=False):
        """Always release the session before returning a Blender operator result."""
        if self.session is not None:
            self.session.close(confirmed)
        return {'FINISHED'} if confirmed else {'CANCELLED'}

    def cancel(self, context):
        """Handle cancellation requested by Blender itself."""
        self.finish()
