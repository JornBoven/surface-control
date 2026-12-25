"""Surface Control extension entry point; metadata lives in the manifest."""

# Importing exposes these functions; Blender calls them when enabling/disabling
# the add-on. The import itself does not call register().
from .registration import register, unregister
