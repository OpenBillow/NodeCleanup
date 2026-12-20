# Contributing to Node Cleanup

Bug reports, ideas and pull requests are welcome.

## Reporting a bug

Use the **Bug report** form under [Issues](https://github.com/OpenBillow/NodeCleanup/issues/new/choose). Please attach a .blend file that shows the problem: layout bugs can rarely be fixed without one.

## Pull requests

1. Fork the repository and make your change on a branch.
2. Run the tests in Blender (headless) and check that each one ends with `fails=0`:

   ```
   blender -b --python tests/bl_test.py -- /tmp/out.json synth
   blender -b --python tests/bl_test.py -- /tmp/out.json reroutes remove synth
   blender -b --python tests/dedupe_test.py
   blender -b --python tests/safety_test.py
   blender -b --python tests/bundle_test.py
   blender -b --python tests/zone_test.py
   blender --python tests/gui_viewer_test.py
   ```

   The last one opens Blender's window for a few seconds: Viewer nodes only behave like they do for users in the GUI.

   Run them in at least one current Blender release. If your change touches older-Blender code paths, run them there too: the add-on supports Blender 2.93 and newer.
3. Open a pull request saying what it changes, why, and which Blender versions you tested.

### The one rule that matters

**Arranging must never change what a node tree computes.** Every input must stay fed by the same output, in the same order (multi-input sockets such as Join Geometry), muted or not. `arrange_tree` checks this after every run and puts the tree back if anything differs. Don't weaken that check. If your change adds a new way of touching links, add a case to `tests/safety_test.py` for it.

Merging nodes follows the same rule: a node may only be merged if the result is the same on every frame. Animated nodes, outputs, viewers, zones and bakes are never merged.

### Style

- Plain Python, no dependencies beyond Blender's `bpy`.
- `layout.py` is pure Python with no `bpy` import, so the layout can be tested and reasoned about on its own; keep it that way.
- Keep changes focused: one fix or feature per pull request.

## Licence

Node Cleanup is licensed under GPL-3.0-or-later. By submitting a pull request you agree that your contribution is licensed under the same terms.
