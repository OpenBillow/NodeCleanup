"""GUI run: blender [file.blend] --python gui_viewer_test.py
A Viewer node (Blender 5.x) drops a socket as soon as its link is removed, but
only in the GUI, so this cannot run headless. Arranging (with and without
reroutes, with a user reroute in front of the Viewer) and Restore must leave the
Viewer's sockets and the wiring exactly as they were. Prints GVTEST ... fails=N."""
import sys, os
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import bpy
from node_cleanup import arrange as A

fails = []


def build(user_reroute):
    g = bpy.data.node_groups.new("gv_%d" % user_reroute, "GeometryNodeTree")
    cube = g.nodes.new("GeometryNodeMeshCube")
    prev = cube
    for i in range(5):                                   # long enough for reroutes
        m = g.nodes.new("GeometryNodeTransform")
        g.links.new(prev.outputs[0], m.inputs[0])
        prev = m
    cmp_ = g.nodes.new("FunctionNodeCompare")
    g.links.new(g.nodes.new("GeometryNodeInputPosition").outputs[0], cmp_.inputs[0])
    # Connect the Viewer the way a user does (Ctrl+Shift+click): Blender then marks its
    # items auto_remove, which is what makes a Viewer drop a socket when unlinked.
    # (Setting auto_remove from Python crashes Blender 5.2.)
    link_viewer(g, cube)
    link_viewer(g, cmp_)
    v = next(n for n in g.nodes if n.bl_idname == "GeometryNodeViewer")
    v.name = "Viewer"
    if user_reroute and len(v.inputs) > 1 and v.inputs[1].is_linked:
        l = v.inputs[1].links[0]
        src = l.from_socket
        r = g.nodes.new("NodeReroute")
        g.links.new(src, r.inputs[0])
        g.links.new(r.outputs[0], v.inputs[1])
    return g


def link_viewer(g, node):
    win = bpy.context.window_manager.windows[0]
    area = max(win.screen.areas, key=lambda a: a.width * a.height)
    area.type = "NODE_EDITOR"
    sp = area.spaces.active
    sp.tree_type = "GeometryNodeTree"
    sp.pin = True
    sp.node_tree = g
    region = next(r for r in area.regions if r.type == "WINDOW")
    for n in g.nodes:
        n.select = False
    node.select = True
    g.nodes.active = node
    with bpy.context.temp_override(window=win, area=area, region=region, space_data=sp):
        bpy.ops.node.link_viewer()


def viewer(g):
    v = g.nodes["Viewer"]
    return [(s.name, s.bl_idname, len(s.links)) for s in v.inputs]


def run():
    try:
        if not hasattr(bpy.types.GeometryNodeViewer.bl_rna.properties.get("viewer_items", None), "fixed_type"):
            print("GVTEST %s no viewer items in this version" % bpy.app.version_string)
            return
        for ur in (False, True):
            for rr in (False, True):
                g = build(ur)
                tag = "user_reroute=%d reroutes=%d" % (ur, rr)
                v0, c0 = viewer(g), A.connectivity(g)
                try:
                    A.arrange_tree(g, use_reroutes=rr, remove_reroutes=True)
                    if viewer(g) != v0:
                        fails.append(tag + ": viewer changed %s -> %s" % (v0, viewer(g)))
                    A.restore_tree(g)
                    if viewer(g) != v0 or A.connectivity(g) != c0:
                        fails.append(tag + ": restore changed viewer %s -> %s" % (v0, viewer(g)))
                except RuntimeError as e:
                    fails.append(tag + ": " + str(e))
        for f in fails:
            print("GVFAIL", f)
        print("GVTEST %s fails=%d" % (bpy.app.version_string, len(fails)))
    except Exception:
        import traceback
        traceback.print_exc()
    finally:
        bpy.ops.wm.quit_blender()


bpy.app.timers.register(lambda: run(), first_interval=1.0)
