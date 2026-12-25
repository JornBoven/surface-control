"""Non-modal Blender operators for Surface Control."""

import bpy

from ..controller_types import SIMULATION_CONTROLLER_TYPES
from ..controllers import missing_data
from ..controllers.actions import active_item, remove_controller
from ..nodes.controller_nodes import set_simulation_settings


# ─────────────────────────────────────────────────────────────────────────────
#  Availability and controller maintenance
# ─────────────────────────────────────────────────────────────────────────────

def editable_item(context):
    """Common availability check for actions that edit the active list item."""
    obj = context.active_object
    return (obj is not None and obj.type == 'MESH' and obj.mode == 'OBJECT'
            and obj.is_editable and obj.data.is_editable
            and active_item(obj) is not None)


class SRF_FREE_OT_remove_controller(bpy.types.Operator):
    """Remove the active UI-list controller and its unshared resources"""
    bl_idname = 'srf_free.remove_controller'
    bl_label = 'Remove Controller'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return editable_item(context)

    @missing_data.check_after
    def execute(self, context):
        try:
            name = remove_controller(context)
        except (KeyError, ValueError, RuntimeError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        self.report({'INFO'}, f'Removed {name}')
        return {'FINISHED'}


class SRF_FREE_OT_repair_missing(bpy.types.Operator):
    """Restore a missing resource without resetting the controller's other data"""
    bl_idname = 'srf_free.repair_missing'
    bl_label = 'Repair Missing Data'
    bl_options = {'REGISTER', 'UNDO'}

    index: bpy.props.IntProperty(default=-1, options={'HIDDEN'})
    object_name: bpy.props.StringProperty(options={'HIDDEN'})
    issue: bpy.props.StringProperty(options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        return editable_item(context)

    @missing_data.check_after
    def execute(self, context):
        obj = context.active_object
        # A warning button remembers its row and object. Reject stale buttons
        # instead of repairing a different item after the selection changes.
        index = obj.SRF_Free_active_index if self.index < 0 else self.index
        if (self.object_name and obj.name != self.object_name) or not 0 <= index < len(obj.SRF_Free_items):
            self.report({'ERROR'}, 'The controller list changed; click its warning again')
            return {'CANCELLED'}
        item = obj.SRF_Free_items[index]
        issues = missing_data.item_issues(obj, item)
        issue = self.issue
        if not issue and issues:
            issue = issues[0]
        if issue not in issues:
            return {'FINISHED'}
        try:
            missing_data.repair(context, obj, item, issue)
        except (OSError, KeyError, ValueError, RuntimeError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        self.report({'INFO'}, f'Restored {missing_data.LABELS[issue]} for {item.name}')
        return {'FINISHED'}


# ─────────────────────────────────────────────────────────────────────────────
#  Controller menu
# ─────────────────────────────────────────────────────────────────────────────

class SRF_FREE_OT_controller_actions(bpy.types.Operator):
    """Show placement, simulation and shared controller settings"""
    bl_idname = 'srf_free.controller_actions'
    bl_label = 'Controller Actions'
    bl_options = {'INTERNAL'}

    def execute(self, context):
        missing_data.find_missing(context.active_object)
        bpy.ops.wm.call_menu(name='SRF_FREE_MT_controller_actions')
        return {'FINISHED'}


# ─────────────────────────────────────────────────────────────────────────────
#  Simulation settings
# ─────────────────────────────────────────────────────────────────────────────

class SRF_FREE_OT_set_simulation_settings(bpy.types.Operator):
    """Enable and set simulation for all controllers of the selected type on this object"""
    bl_idname = 'srf_free.set_simulation_settings'
    bl_label = 'Set Simulation Settings'
    bl_options = {'REGISTER', 'UNDO'}

    damp: bpy.props.FloatProperty(name='Damp', default=.5, min=0, max=1, subtype='FACTOR',
        description='Reduce momentum and oscillation')
    stiffness: bpy.props.FloatProperty(name='Stiffness', default=.5, min=0, max=1, subtype='FACTOR',
        description='Spring strength pulling back to the attachment point')
    max_distance: bpy.props.FloatProperty(name='Max', default=.1, min=0, subtype='DISTANCE',
        description='Soft limit on simulation displacement in object space')
    max_from_radius: bpy.props.BoolProperty(name='Max from Radius', default=True,
        description="Use 20% of each controller's saved radius as its Max distance")

    @classmethod
    def poll(cls, context):
        return (editable_item(context)
                and active_item(context.active_object).type in SIMULATION_CONTROLLER_TYPES)

    def invoke(self, context, event):
        # An empty title leaves only the properties and the OK/Cancel buttons.
        return context.window_manager.invoke_props_dialog(self, width=340, title='', confirm_text='OK')

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, 'damp')
        layout.prop(self, 'stiffness')
        row = layout.row()
        row.enabled = not self.max_from_radius
        row.prop(self, 'max_distance')
        layout.prop(self, 'max_from_radius')

    @missing_data.check_after
    def execute(self, context):
        obj = context.active_object
        item = active_item(obj)
        try:
            count = set_simulation_settings(obj, item.type, damp=self.damp, stiffness=self.stiffness,
                                            maximum=self.max_distance, max_from_radius=self.max_from_radius)
        except (KeyError, ValueError, RuntimeError) as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        self.report({'INFO'}, f'Set simulation settings for {count} controller(s)')
        return {'FINISHED'}
