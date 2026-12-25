"""Register properties before the UI that uses them; remove them in reverse."""

import bpy

from .properties import SRF_FREE_Item_Property, SRF_FREE_Object_Property, SRF_FREE_Scene_Property
from .controllers.actions import select_item_resources
from .operators.operators import (
    SRF_FREE_OT_controller_actions, SRF_FREE_OT_remove_controller, SRF_FREE_OT_repair_missing,
    SRF_FREE_OT_set_simulation_settings,
)
from .operators.modal import SRF_FREE_OT_modal
from .placement import session
from .ui import icons
from .ui.interface import (
    SRF_FREE_UL_items, SRF_FREE_MT_controller_actions, SRF_FREE_MT_weight_mode,
    SRF_FREE_PT_surface_control,
)


# ─────────────────────────────────────────────────────────────────────────────
#  Constants
# ─────────────────────────────────────────────────────────────────────────────

CLASSES = (
    SRF_FREE_Item_Property,
    SRF_FREE_Object_Property,
    SRF_FREE_Scene_Property,
    SRF_FREE_OT_modal,
    SRF_FREE_OT_controller_actions,
    SRF_FREE_OT_remove_controller,
    SRF_FREE_OT_repair_missing,
    SRF_FREE_OT_set_simulation_settings,
    SRF_FREE_UL_items,
    SRF_FREE_MT_weight_mode,
    SRF_FREE_MT_controller_actions,
    SRF_FREE_PT_surface_control,
)

_registered_classes = []
_registered_properties = []


# ─────────────────────────────────────────────────────────────────────────────
#  Register
# ─────────────────────────────────────────────────────────────────────────────

def register():
    """Expose classes and saved settings, undoing incomplete registration."""
    if hasattr(bpy.types, 'SRF_PT_surface_control'):
        raise RuntimeError('Disable Surface Control Pro before enabling Surface Control')
    if _registered_classes:
        raise RuntimeError('Surface Control is already enabled')

    try:
        icons.register()
        for cls in CLASSES:
            bpy.utils.register_class(cls)
            _registered_classes.append(cls)

        # Their PropertyGroup classes must be registered before attaching data.
        properties = (
            (bpy.types.Object, 'SRF_Free_items', bpy.props.CollectionProperty(type=SRF_FREE_Item_Property)),
            (bpy.types.Object, 'SRF_Free_active_index', bpy.props.IntProperty(
                name="Active Controller", default=0, min=0, update=select_item_resources)),
            (bpy.types.Object, 'SRF_Free_Properties', bpy.props.PointerProperty(type=SRF_FREE_Object_Property)),
            (bpy.types.Scene, 'SRF_Free_Properties', bpy.props.PointerProperty(type=SRF_FREE_Scene_Property)),
        )
        for owner, name, value in properties:
            setattr(owner, name, value)
            _registered_properties.append((owner, name))
    except Exception:
        _remove_registration()
        raise


# ─────────────────────────────────────────────────────────────────────────────
#  Unregister
# ─────────────────────────────────────────────────────────────────────────────

def _remove_registration():
    """Release only properties and classes registered by this module."""
    for owner, name in reversed(_registered_properties):
        if hasattr(owner, name):
            delattr(owner, name)
    _registered_properties.clear()
    for cls in reversed(_registered_classes):
        bpy.utils.unregister_class(cls)
    _registered_classes.clear()
    icons.unregister()


def unregister():
    """End active placement before removing its data and UI."""
    try:
        session.unregister()
    finally:
        _remove_registration()
