# Surface Control

Surface Control adds bone-driven surface controllers to meshes. Each
controller is attached to one surface point and deforms the area around it.

Requires Blender 5.1 or newer. Licensed under GPL-3.0-or-later; see `LICENSE`.

## Installation

1. Disable Surface Control Pro if it is enabled. Only one edition can be
   enabled at a time; enabling the second reports which one to disable.
2. Download `surface_control-0.1.0.zip` from
   https://github.com/JornBoven/surface-control/releases without extracting it.
3. In Blender, open **Edit > Preferences > Get Extensions**, open the menu at
   the top right and choose **Install from Disk...**, then select the ZIP.
   The extension is enabled after installation.

The editions save separate controller records, so a file's controllers are only
listed by the edition that created them. Setups are not converted between
editions.

## Usage

1. Select a mesh in Object Mode and open the **Surface Control** tab in
   the 3D Viewport sidebar.
2. Click the controller button beside the list, then click the surface.
3. Move the mouse to set the influence radius and twist, then click or press
   Enter. Press X, Y or Z to lock the twist to a world axis; press it again to
   unlock. Esc or right-click cancels.
4. Pose the controller's control bone to deform the surface.

The arrow button beside the list opens the controller menu:

- **Placement** moves the selected controller and keeps its painted weights.
- **Weight and Twist** sets a new radius and twist and rebuilds its weights.
- **Set Simulation Settings** enables and tunes the spring simulation of all
  controllers on the mesh.
- **Weight Mode** measures weights along the connected **Surface** or by
  straight-line **Volume** distance, which also reaches disconnected parts.
- The armature field selects the armature used for new control bones. With none
  selected, one is created.

Double-click a controller to rename it; its node, frame, vertex group and bones
follow the new name. Selecting a controller selects its vertex group, its node
frame and the modifier. The trash button removes the controller and the
resources no other controller uses. A controller with missing data is shown as
a warning; click it, or use the menu, to repair that data.

## Node setup

Each mesh has one Geometry Nodes modifier named `SRF_Controllers`, using its
own node group named `SRF_Controllers_<object name>`. Controllers are chained in
list order between Group Input and Group Output. Each controller frame holds an
`SRF_Free_Control` node and a FLOAT Named Attribute node that reads the
controller's vertex group.

A new modifier is placed before the first modifier that changes mesh indices,
such as Subdivision Surface, so stored surface attachments stay valid. An
existing modifier keeps its position. Node groups and actions shared with a
duplicated object are copied before they are edited.

## Reporting issues

Report bugs and suggest features at
https://github.com/JornBoven/surface-control/issues. For bugs, include your
Blender version, the Surface Control version and the steps that cause the
problem.

## Building

Run Blender's extension commands from this folder, writing the package to a
folder outside it:

```text
blender --command extension build --output-dir ../dist
blender --command extension validate ../dist/surface_control-0.1.0.zip
```

The manifest lists every packaged file.
