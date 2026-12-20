"""Run inside Blender: blender -b [file.blend] --python bl_test.py -- out.json [reroutes] [remove] [synth]"""
import sys, os, json, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
import bpy
from node_cleanup import arrange as A, labels as LB
from common import dump, positions, links_set, all_trees, build_synth

argv = sys.argv[sys.argv.index("--") + 1:]
out_path = argv[0]
reroutes = "reroutes" in argv[1:]
remove_rr = "remove" in argv[1:]
if "synth" in argv[1:]:
    build_synth()


def real_src(sock):
    n = sock.node
    while n.bl_idname == "NodeReroute" and n.inputs[0].is_linked:
        n = n.inputs[0].links[0].from_node
    return n.name


def multi_order(t):
    o = []
    for n in t.nodes:
        for s in n.inputs:
            if getattr(s, "is_multi_input", False):
                o.append((n.name, [real_src(l.from_socket) for l in s.links]))
    return sorted(o)


def arr(t):
    st = A.arrange_tree(t, use_reroutes=reroutes, remove_reroutes=remove_rr)
    if reroutes:
        st["labels"] = LB.label_long_links(t, 300)
    return st


res = {}
fails = []
for name, t in all_trees():
    before = dump(t)
    p0, l0, m0 = positions(t), links_set(t), multi_order(t)
    t0 = time.time()
    st = arr(t)
    dt = time.time() - t0
    if multi_order(t) != m0:
        fails.append(name + ": multi-input order changed")
    if st.get("chains_failed"):
        fails.append(name + ": %d reroute chains failed" % st["chains_failed"])
    dang = [n.name for n in t.nodes if n.bl_idname == "NodeReroute"
            and not (n.inputs[0].is_linked and n.outputs[0].is_linked)]
    if dang:
        fails.append(name + ": dangling reroutes %s" % dang[:3])
    A.restore_tree(t)
    if multi_order(t) != m0:
        fails.append(name + ": multi-input order changed by restore")
    p1, l1 = positions(t), links_set(t)
    bad = [k for k in p0 if k not in p1 or max(abs(a - b) for a, b in zip(p0[k], p1[k])) > 0.01]
    ok = not bad and l0 == l1 and len(t.nodes) == len(p0)
    if not ok:
        fails.append(name + ": restore mismatch %s links_equal=%s" % (bad[:3], l0 == l1))
    arr(t)
    pA = positions(t)
    arr(t)   # running again must give the same result
    pB = positions(t)
    drift = max([max(abs(a - b) for a, b in zip(pA[k], pB[k])) for k in pA if k in pB] or [0])
    if drift > 1.0 or len(pA) != len(pB):
        fails.append(name + ": second run moved nodes by %.1f (%d vs %d nodes)" % (drift, len(pA), len(pB)))
    res[name] = {"before": before, "after": dump(t), "stats": st, "secs": dt, "restore_ok": ok}
json.dump(res, open(out_path, "w"))
for f in fails:
    print("BLFAIL", f)
print("BLTEST %s trees=%d fails=%d maxsecs=%.3f" % (bpy.app.version_string, len(res), len(fails),
      max([r["secs"] for r in res.values()] or [0])))
