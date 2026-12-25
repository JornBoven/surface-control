"""Controller list, action menus and the Surface Control sidebar."""

import bpy

from .icons import ITEM_ICONS, icon_id
from ..controllers.actions import active_item
from ..controllers.missing_data import item_issues, LABELS


# ─────────────────────────────────────────────────────────────────────────────
#  Controller list
# ─────────────────────────────────────────────────────────────────────────────

class SRF_FREE_UL_items(bpy.types.UIList):
    """Display each controller name, or replace it with a repair warning."""

    def draw_item(self, context, layout, data, item, icon, active_data,
                  active_property, index=0, filter_flag=0):
        icon_value = icon_id(ITEM_ICONS.get(item.type, ''))
        # These checks only inspect resources; drawing must not repair or write.
        issues = item_issues(data, item)
        missing = issues[0] if issues else ''
        if self.layout_type in {'DEFAULT', 'COMPACT'}:
            row = layout.row(align=True)
            if missing:
                row.alert = True
                row.alignment = 'LEFT'
                operator = row.operator('srf_free.repair_missing',
                                        text=f'{item.name}: No {LABELS[missing]}', icon='ERROR')
                operator.index = index
                operator.object_name = data.name
            else:
                row.prop(item, "name", text="", emboss=False, icon_value=icon_value)
        elif self.layout_type == 'GRID':
            layout.alignment = 'CENTER'
            if missing:
                layout.alert = True
                operator = layout.operator('srf_free.repair_missing', text="", icon='ERROR')
                operator.index = index
                operator.object_name = data.name
            else:
                layout.label(text="", icon_value=icon_value)


# ─────────────────────────────────────────────────────────────────────────────
#  Action menus
# ─────────────────────────────────────────────────────────────────────────────

class SRF_FREE_MT_weight_mode(bpy.types.Menu):
    """Choose how future weight calculations measure distance."""

    bl_label = "Weight Mode"

    def draw(self, context):
        settings = context.scene.SRF_Free_Properties
        for mode in ('SURFACE', 'VOLUME'):
            self.layout.prop_enum(settings, "weight_mode", mode)


class SRF_FREE_MT_controller_actions(bpy.types.Menu):
    """Offer actions for the active list item and shared scene settings."""

    bl_label = ""

    def draw(self, context):
        layout = self.layout
        obj = context.active_object
        item = active_item(obj)
        has_item = item is not None
        # invoke starts modal placement with a viewport event.
        layout.operator_context = 'INVOKE_REGION_WIN'
        if has_item:
            issues = item_issues(obj, item)
            for issue in issues:
                operator = layout.operator('srf_free.repair_missing',
                                           text=f'Repair {LABELS[issue]}', icon='ERROR')
                operator.index = obj.SRF_Free_active_index
                operator.object_name = obj.name
                operator.issue = issue
            if issues:
                layout.separator()
        placement_row = layout.row()
        placement_row.enabled = has_item
        placement_row.operator("srf_free.modal", text="Placement",
                               icon='RESTRICT_SELECT_OFF').operation = 'PLACEMENT'
        radius_row = layout.row()
        radius_row.enabled = has_item and item.position_count > 0
        radius_row.operator("srf_free.modal", text="Weight and Twist").operation = 'RADIUS'
        if has_item:
            layout.separator()
            layout.operator_context = 'INVOKE_DEFAULT'
            layout.operator('srf_free.set_simulation_settings')
        layout.separator()
        layout.menu("SRF_FREE_MT_weight_mode", text="Weight Mode")
        layout.separator()
        layout.prop(context.scene.SRF_Free_Properties, "armature", text="", icon='ARMATURE_DATA')


# ─────────────────────────────────────────────────────────────────────────────
#  Viewport sidebar
# ─────────────────────────────────────────────────────────────────────────────

class SRF_FREE_PT_surface_control(bpy.types.Panel):
    """Draw the selected mesh's controller list and action buttons."""

    bl_label = "Surface Control"
    bl_idname = "SRF_FREE_PT_surface_control"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Surface Control"

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return (
            context.mode == 'OBJECT'
            and obj is not None
            and obj.type == 'MESH'
            and obj in context.selected_objects
        )

    def draw(self, context):
        layout = self.layout
        obj = context.active_object

        row = layout.row()
        row.template_list(
            "SRF_FREE_UL_items", "srf_free_controllers",
            obj, "SRF_Free_items", obj, "SRF_Free_active_index",
            rows=3,
        )
        buttons = row.column(align=True)
        # Set ADD explicitly even when a controller is selected.
        buttons.operator_context = 'INVOKE_REGION_WIN'
        operator = buttons.operator("srf_free.modal", text="", icon_value=icon_id('add_controller'))
        operator.controller_type = 'CONTROLLER'
        operator.operation = 'ADD'
        buttons.operator_context = 'EXEC_REGION_WIN'

        remove_row = buttons.row(align=True)
        remove_row.enabled = active_item(obj) is not None
        remove_row.operator("srf_free.remove_controller", text="", icon='TRASH')

        buttons.separator(factor=2.0)
        buttons.operator("srf_free.controller_actions", text="", icon='DOWNARROW_HLT')
