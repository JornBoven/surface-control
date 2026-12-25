"""Load the bundled sidebar and list icons."""

from pathlib import Path

import bpy.utils.previews

# ─────────────────────────────────────────────────────────────────────────────
#  Constants
# ─────────────────────────────────────────────────────────────────────────────

ICONS_DIRECTORY = Path(__file__).resolve().parents[1] / "assets" / "icons"
ICON_FILES = {
    'add_controller': 'CONTROLLER.png',
    'list_controller': 'LIST_CONTROLLER.png',
}
ITEM_ICONS = {
    'CONTROLLER': 'list_controller',
}
_previews = None

# ─────────────────────────────────────────────────────────────────────────────
#  Load Icons
# ─────────────────────────────────────────────────────────────────────────────

def icon_id(name):
    """Return Blender's runtime icon handle, or zero for no custom icon."""
    if _previews is None or name not in _previews:
        return 0
    return _previews[name].icon_id


def register():
    """Load images into a preview collection that stays alive while the UI uses it."""
    global _previews
    previews = bpy.utils.previews.new()
    try:
        for name, filename in ICON_FILES.items():
            previews.load(name, str(ICONS_DIRECTORY / filename), 'IMAGE')
    except Exception:
        bpy.utils.previews.remove(previews)
        raise
    _previews = previews


def unregister():
    """Release Blender preview resources when the add-on is disabled."""
    global _previews
    if _previews is not None:
        bpy.utils.previews.remove(_previews)
        _previews = None
