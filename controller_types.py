"""Controller identifiers saved in Blender files and their UI labels."""

# ─────────────────────────────────────────────────────────────────────────────
#  Constants
# ─────────────────────────────────────────────────────────────────────────────

# Blender enum entries are (saved identifier, visible label, tooltip).
CONTROLLER_TYPES = (
    ('CONTROLLER', "Controller", "Surface control driven by a control bone"),
)

SIMULATION_CONTROLLER_TYPES = {'CONTROLLER'}

# Frame RGB: 95% neutral (0.05, 0.05, 0.05) + 5% placement color.
CONTROLLER_FRAME_COLORS = {
    'CONTROLLER': (0.07705, 0.09285, 0.06325),
}

PLACEMENT_SETTINGS = {
    'CONTROLLER': {'minimum_points': 1, 'maximum_points': 1, 'uses_twist': True,
                   'color': (0.591, 0.907, 0.315, 1.0)},
}
