"""Own temporary modifier changes and viewport resources during placement."""

from contextlib import ExitStack

import bpy

from ..modifiers import filtered_modifiers


_sessions = []


# ─────────────────────────────────────────────────────────────────────────────
#  Temporary session resources
# ─────────────────────────────────────────────────────────────────────────────

class PlacementSession:
    """Own temporary Blender state and release it on confirm, cancel or error.

    ExitStack stores context managers and cleanup callbacks. Closing it runs
    those cleanups in reverse order, even when placement stops partway through.
    """
    def __init__(self, context, obj):
        self.context = context
        self.obj = obj
        self.scene = context.scene
        self.area = context.area
        self.region = context.region
        self.cursor_hidden = False
        self.stack = ExitStack()
        self.closed = False
        _sessions.append(self)

    def prepare_surface(self):
        """Hide index-changing modifiers until this session closes."""
        self.stack.enter_context(filtered_modifiers(self.obj))
        self.context.view_layer.update()

    def start_preview(self, draw, operator):
        """Install session-only preview drawing and a viewport-navigation timer."""
        # Register each cleanup immediately after acquiring its resource.
        handle = bpy.types.SpaceView3D.draw_handler_add(draw, (operator,), 'WINDOW', 'POST_VIEW')
        self.stack.callback(bpy.types.SpaceView3D.draw_handler_remove, handle, 'WINDOW')
        # The timer lets a stationary cursor react to viewport navigation.
        timer = self.context.window_manager.event_timer_add(0.1, window=self.context.window)
        self.stack.callback(self.context.window_manager.event_timer_remove, timer)
        self.stack.callback(self.set_cursor_hidden, False)
        self.stack.callback(self.context.workspace.status_text_set, None)

    def set_cursor_hidden(self, hidden):
        """Balance Blender's modal cursor override only when visibility changes."""
        if hidden and not self.cursor_hidden:
            self.context.window.cursor_modal_set('NONE')
            self.cursor_hidden = True
        elif not hidden and self.cursor_hidden:
            self.context.window.cursor_modal_restore()
            self.cursor_hidden = False

    def close(self, confirmed=False):
        """Release the session's temporary resources exactly once."""
        if self.closed:
            return
        self.closed = True
        try:
            self.stack.close()
        finally:
            _sessions.remove(self)
            self.context.view_layer.update()
            self.area.tag_redraw()


# ─────────────────────────────────────────────────────────────────────────────
#  Add-on shutdown
# ─────────────────────────────────────────────────────────────────────────────

def unregister():
    """Close active sessions before the add-on's classes are unregistered."""
    # close removes entries from _sessions, so iterate over a separate list.
    for session in list(_sessions):
        session.close()
