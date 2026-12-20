"""blender -b file.blend --python real_test.py -- tree_name dims.json out.json [reroutes]
Arrange one tree from a real file, using node sizes captured from the GUI."""
import sys, os, json, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..")); sys.path.insert(0, HERE)
import bpy
from node_cleanup import arrange as A
from common import dump, connectivity
argv = sys.argv[sys.argv.index("--") + 1:]
name, dims_path, out = argv[0], argv[1], argv[2]
A.DIMS.update({k: tuple(v) for k, v in json.load(open(dims_path))["dims"].items()})
g = bpy.data.node_groups[name]
before = dump(g)
c0 = connectivity(g)
t0 = time.time()
st = A.arrange_tree(g, use_reroutes="reroutes" in argv[3:], remove_reroutes="keep" not in argv[3:])
dt = time.time() - t0
c1 = connectivity(g)
for k in sorted(set(c0) | set(c1)):
    if c0.get(k) != c1.get(k):
        print("CONNFAIL", k, c0.get(k), "->", c1.get(k))
json.dump({"R": {"before": before, "after": dump(g), "secs": dt, "restore_ok": True}}, open(out, "w"))
print("REAL", st, "%.2fs" % dt)
for n in g.nodes:
    if n.bl_idname == "NodeReroute" and not (n.inputs[0].is_linked and n.outputs[0].is_linked):
        print("DANGLING", n.name, "in", n.inputs[0].is_linked, "out", n.outputs[0].is_linked,
              n.inputs[0].links[0].from_node.name if n.inputs[0].is_linked else "")
