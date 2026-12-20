"""GUI run (real node sizes): blender file.blend --python gui_test.py -- out.json [reroutes]"""
import sys, os, json, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..")); sys.path.insert(0, HERE)
import bpy
from node_cleanup import arrange as A
from common import dump, positions, links_set, all_trees

argv = sys.argv[sys.argv.index("--") + 1:]
out_path = argv[0]; reroutes = "reroutes" in argv[1:]

def run():
    try:
        win = bpy.context.window_manager.windows[0]
        area = max(win.screen.areas, key=lambda a: a.width * a.height)
        area.type = "NODE_EDITOR"
        region = [r for r in area.regions if r.type == "WINDOW"][0]
        sp = area.spaces.active
        def show(t):
            sp.tree_type = t.bl_idname
            sp.pin = True
            sp.node_tree = t
            with bpy.context.temp_override(window=win, area=area, region=region):
                bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=1)
        res = {}
        for name, t in all_trees():
            show(t)
            before = dump(t); p0, l0 = positions(t), links_set(t)
            t0 = time.time()
            st = A.arrange_tree(t, use_reroutes=reroutes)
            dt = time.time() - t0
            A.restore_tree(t)
            p1, l1 = positions(t), links_set(t)
            bad = [k for k in p0 if k not in p1 or max(abs(a - b) for a, b in zip(p0[k], p1[k])) > 0.01]
            A.arrange_tree(t, use_reroutes=reroutes)
            show(t)
            after = dump(t)
            res[name] = {"before": before, "after": after, "stats": st, "secs": dt,
                         "restore_ok": not bad and l0 == l1, "restore_bad": bad[:5]}
        json.dump(res, open(out_path, "w"))
        print("GUITEST done", len(res))
    except Exception:
        import traceback; traceback.print_exc()
    bpy.ops.wm.quit_blender()

bpy.app.timers.register(run, first_interval=1.0)
