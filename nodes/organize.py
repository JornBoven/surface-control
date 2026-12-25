"""Space controller frames between the modifier's Group Input and Group Output."""

from ..modifiers import CONTROLLERS_NAME, geometry_endpoints


FRAME_PADDING = 30
FRAME_MARGIN = 100


# ─────────────────────────────────────────────────────────────────────────────
#  Place controller frames in their connection order
# ─────────────────────────────────────────────────────────────────────────────

def position_controller_frames(tree, nodes, source, target):
    """Set frame order and height; organize_nodes supplies the spacing.

    Controller frames follow the unframed Group Input in list order. Other
    top-level frames keep their relative order after them, and the Group Output
    moves level with the Group Input.
    """
    frames = [node.parent for node in nodes]
    others = [node for node in tree.nodes
              if node.type == 'FRAME' and node.parent is None and node not in frames]
    others.sort(key=lambda node: node.location.x)
    for index, frame in enumerate(frames + others, start=1):
        frame.location.x = source.location.x + index * FRAME_MARGIN
    for frame in frames:
        frame.location.y = source.location.y
    if target.parent is None:
        target.location.y = source.location.y


# ─────────────────────────────────────────────────────────────────────────────
#  Measure frame contents and apply spacing
# ─────────────────────────────────────────────────────────────────────────────

def frame_bounds(frame, children):
    """Return left/right bounds relative to the frame, including nested frames.

    Auto-sized frames follow their contents. Read child locations and widths
    because Blender's dimensions can be zero or stale until the editor redraws.
    """
    bounds = []
    for node in children.get(frame, ()):
        if node.type == 'FRAME':
            left, right = frame_bounds(node, children)
        else:
            left, right = 0, node.width
        # Child locations are relative to their parent frame.
        bounds.append((node.location.x + left, node.location.x + right))
    if not bounds:
        return 0, frame.width
    left = min(left for left, right in bounds) - FRAME_PADDING
    right = max(right for left, right in bounds) + FRAME_PADDING
    if not frame.shrink:
        left = min(0, left)
        right = max(frame.width, right)
    return left, right


def organize_nodes(obj, margin=FRAME_MARGIN):
    """Arrange top-level frames left to right, then place the Group Output.

    Keep the existing X order, vertical positions and layouts inside frames.
    The unframed Group Input stays put and the first frame starts after it.
    Nested frames travel with their parent; loose nodes and links stay intact.
    Call this once at the end of each add-on action that changes the nodes.
    """
    if margin < 0:
        raise ValueError('Frame margin cannot be negative')
    modifier = obj.modifiers.get(CONTROLLERS_NAME)
    if modifier is None or modifier.type != 'NODES' or modifier.node_group is None:
        return
    tree = modifier.node_group
    # Leave the layout of a linked duplicate's still-shared tree alone.
    if tree.library is not None or tree.users > 1:
        return
    children = {}
    for node in tree.nodes:
        children.setdefault(node.parent, []).append(node)
    frames = [node for node in children.get(None, ()) if node.type == 'FRAME']
    # Sort before moving anything; equal X positions retain collection order.
    frames.sort(key=lambda frame: frame.location.x)
    source, target = geometry_endpoints(tree)
    if source is not None and source.parent is None:
        next_left = source.location.x + source.width + margin
    else:
        next_left = 0
    moves = []
    for frame in frames:
        left, right = frame_bounds(frame, children)
        moves.append((frame, frame.location.x, next_left - left))
        next_left += right - left + margin
    if target is not None and target.parent is None:
        moves.append((target, target.location.x, next_left))

    # Calculate all moves first, then apply them. Keep original X coordinates
    # so an assignment failure can restore the complete layout.
    try:
        for node, old_x, new_x in moves:
            node.location.x = new_x
    except Exception:
        for node, old_x, new_x in moves:
            node.location.x = old_x
        raise
