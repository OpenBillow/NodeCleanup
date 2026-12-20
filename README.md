# Node Cleanup

A free Blender add-on that arranges any node tree into a compact, readable layout: geometry nodes, shaders, compositing and node groups. It respects your frames and never changes what the tree does.

More information and before/after screenshots: https://openbillow.com/node-cleanup/

## Download

Get the zip from the [latest release](https://github.com/OpenBillow/NodeCleanup/releases/latest):

- **Blender 4.2 and newer:** `node_cleanup-<version>.zip`. Drag it into Blender, or use Edit > Preferences > Get Extensions > Install from Disk.
- **Blender 2.93 to 4.1:** `node_cleanup.zip`. Install it in Edit > Preferences > Add-ons > Install.

Do not use GitHub's green **Code > Download ZIP** button: that zip holds the whole repository and Blender cannot install it.

## Use

Tested in Blender 2.93 to 5.3, and in the 5.4 alpha.

In any node editor open the sidebar (N), go to the **Arrange** tab and press **Arrange Nodes**. It is also in the Node menu.

It only changes the node tree shown in that editor. Node groups used in the tree are left as they are; to arrange the inside of a group, open it with Tab and press Arrange Nodes there.

- **Reroutes** (optional): links that skip columns go around nodes instead of behind them; long ones are labelled at each end.
- **Merge Duplicates First / Merge Duplicate Nodes:** merges nodes with the same type, settings, values and inputs. Nodes with keyframes or drivers, outputs, viewers, zones and bakes are never merged.
- **Bundle Long Links** (Blender 5.1+): several long links into one node travel as one bundle; **Unbundle** takes them apart.
- **Selected Only**: arrange just the selected nodes (and the contents of selected frames).
- Geometry-node zones (Repeat, For Each Element, Simulation) are kept together as blocks, like frames.

After every arrange the add-on checks that each input is still fed by the same output, in the same order, muted or not; if not, it puts the tree back and says so. Ctrl+Z undoes an arrange, and **Restore Previous Layout** undoes the last arrange on a tree, even after saving and reopening the file.

## Tests

The tests run inside Blender, headless:

```
blender -b --python tests/bl_test.py -- /tmp/out.json synth
blender -b --python tests/dedupe_test.py
blender -b --python tests/safety_test.py
blender -b --python tests/bundle_test.py
```

Each prints a summary line such as `SFTEST 5.2.2 fails=0`.

## How it was made

Node Cleanup was written with Claude, Anthropic's AI assistant, directed and reviewed by OpenBillow. Every change is checked by an automated test suite in Blender, and the add-on verifies after each arrange that your node tree is wired exactly as before.

## Licence

GPL-3.0-or-later (see `node_cleanup/LICENSE`). Made by [OpenBillow](https://openbillow.com). Bugs and ideas: [issues](https://github.com/OpenBillow/NodeCleanup/issues).
