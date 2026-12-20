"""blender -b --python safety_test.py : Arrange/Restore must never change what a tree computes.

Covers muted links through reroutes, Restore after the user rewired the tree,
rollback when a stage fails, and reroute loops in the labelling code."""
import sys, os
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import bpy
from node_cleanup import arrange as A, labels as LB

fails = []
HAS_MUTE = hasattr(bpy.types.NodeLink, "is_muted")


def check(name, cond, info=""):
    if not cond:
        fails.append("%s %s" % (name, info))


def group(name):
    return bpy.data.node_groups.new(name, "ShaderNodeTree")


def N(t, idn, name=None):
    n = t.nodes.new(idn)
    if name:
        n.name = name
    return n


L = lambda t, a, ai, b, bi: t.links.new(a.outputs[ai], b.inputs[bi])


def wiring(t):
    """Independent of the add-on: real source of every input and whether any
    link on the way is muted."""
    out = {}
    for n in t.nodes:
        if n.bl_idname == "NodeReroute":
            continue
        for i, s in enumerate(n.inputs):
            for l in s.links:
                muted, src, k = bool(getattr(l, "is_muted", False)), l.from_socket, 0
                while src.node.bl_idname == "NodeReroute" and src.node.inputs[0].is_linked and k < 1000:
                    l2 = src.node.inputs[0].links[0]
                    muted, src, k = muted or bool(getattr(l2, "is_muted", False)), l2.from_socket, k + 1
                out.setdefault((n.name, i), []).append((src.node.name, muted))
    return dict((k, sorted(v)) for k, v in out.items())


def state(t):
    pos = dict((n.name, tuple(round(v, 2) for v in A.abs_loc(n))) for n in t.nodes)
    links = sorted((l.from_node.name, l.to_node.name, l.to_socket.identifier,
                    bool(getattr(l, "is_muted", False))) for l in t.links)
    return pos, links


def ladder(t, steps=6):
    """Value -> a row of Math nodes, plus long links from the Value into the
    far end, so reroutes mode has something to route."""
    src = N(t, "ShaderNodeValue", "Src")
    row, prev = [], src
    for i in range(steps):
        m = N(t, "ShaderNodeMath", "M%d" % i)
        m.location = (200 * (i + 1), 0)
        L(t, prev, 0, m, 0)
        row.append(m)
        prev = m
    return src, row


# ---- 1. dissolving a reroute keeps a muted input link muted ------------------------
if HAS_MUTE:
    t = group("sf_mute_dissolve")
    a, r, m = N(t, "ShaderNodeValue", "A"), N(t, "NodeReroute", "R"), N(t, "ShaderNodeMath", "M")
    L(t, a, 0, r, 0).is_muted = True
    L(t, r, 0, m, 0)
    w0, s0 = wiring(t), state(t)
    A.arrange_tree(t, remove_reroutes=True)
    check("mute dissolve: reroute removed", "R" not in t.nodes)
    check("mute dissolve: still muted", wiring(t) == w0, "%s -> %s" % (w0, wiring(t)))
    check("mute dissolve: restore is full", A.restore_tree(t) == "full")
    check("mute dissolve: restore exact", state(t) == s0)

    # the guard itself must see muting: a live link is not the same as a muted one
    t = group("sf_mute_guard")
    a, m = N(t, "ShaderNodeValue", "A"), N(t, "ShaderNodeMath", "M")
    l = L(t, a, 0, m, 0)
    c_live = A.connectivity(t)
    l.is_muted = True
    check("guard: muting changes connectivity", A.connectivity(t) != c_live)

    # ---- 2. muted and live links from one socket through shared reroutes ----------
    for first_muted in (True, False):
        t = group("sf_mute_shared_%d" % first_muted)
        src, row = ladder(t)
        la = L(t, src, 0, row[-1], 1)
        lb = L(t, src, 0, row[-2], 1)
        (la if first_muted else lb).is_muted = True
        w0 = wiring(t)
        st = A.arrange_tree(t, use_reroutes=True)
        check("mute shared %d: reroutes were made" % first_muted, st["reroutes_added"] > 0, str(st))
        check("mute shared %d: wiring kept" % first_muted, wiring(t) == w0, "%s -> %s" % (w0, wiring(t)))
        A.restore_tree(t)
        check("mute shared %d: restore" % first_muted, wiring(t) == w0 and
              not any(n.bl_idname == "NodeReroute" for n in t.nodes))

# ---- 3. Restore after the user rewired the tree: positions only ----------------------
t = group("sf_restore_edit")
a, c = N(t, "ShaderNodeValue", "A"), N(t, "ShaderNodeValue", "C")
r, m = N(t, "NodeReroute", "R"), N(t, "ShaderNodeMath", "M")
a.location, c.location, r.location, m.location = (0, 0), (0, -300), (150, 40), (700, 250)
L(t, a, 0, r, 0); L(t, r, 0, m, 0)
p0 = state(t)[0]
A.arrange_tree(t, remove_reroutes=True)
check("restore edit: arrange moved something", state(t)[0]["M"] != p0["M"])
L(t, c, 0, m, 0)                                  # the user's edit
res = A.restore_tree(t)
check("restore edit: positions only", res == "positions", str(res))
check("restore edit: user's link kept", wiring(t).get(("M", 0)) == [("C", False)], str(wiring(t)))
check("restore edit: reroute not brought back", "R" not in t.nodes)
p1 = state(t)[0]
check("restore edit: positions back", all(p1[k] == p0[k] for k in ("A", "C", "M")), "%s vs %s" % (p1, p0))
check("restore edit: snapshot used up", not A.has_snapshot(t))

# untouched tree: full restore, reroute and all
t = group("sf_restore_full")
a, r, m = N(t, "ShaderNodeValue", "A"), N(t, "NodeReroute", "R"), N(t, "ShaderNodeMath", "M")
a.location, r.location, m.location = (0, 0), (150, 40), (700, 250)
L(t, a, 0, r, 0); L(t, r, 0, m, 0)
s0 = state(t)
A.arrange_tree(t, remove_reroutes=True)
N(t, "ShaderNodeValue", "Unrelated")              # adding a loose node is not a rewire
check("restore full: result", A.restore_tree(t) == "full")
t.nodes.remove(t.nodes["Unrelated"])
check("restore full: exact", state(t) == s0)

# ---- 4. a stage that fails leaves the tree exactly as it was -------------------------
for stage in ("_write_positions", "_place_roots"):
    t = group("sf_fail_" + stage)
    src, row = ladder(t)
    L(t, src, 0, row[-1], 1)
    ur = N(t, "NodeReroute", "UserR")              # a user reroute that gets dissolved first
    t.links.new(row[0].outputs[0], ur.inputs[0]); t.links.new(ur.outputs[0], row[2].inputs[1])
    A.arrange_tree(t, use_reroutes=True, remove_reroutes=False)   # leaves a snapshot + auto reroutes
    prev_snap, s0, w0 = t[A.SNAP], state(t), wiring(t)
    real = getattr(A, stage)

    def boom(*args, **kw):
        if stage == "_write_positions":
            real(*args, **kw)                      # fail as late as possible
        raise ValueError("injected")

    setattr(A, stage, boom)
    try:
        A.arrange_tree(t, hgap=200.0, use_reroutes=True, remove_reroutes=True)
        check("fail %s: raised" % stage, False)
    except RuntimeError as e:
        check("fail %s: message names the cause" % stage, "injected" in str(e), str(e))
    finally:
        setattr(A, stage, real)
    s1 = state(t)
    check("fail %s: nodes and positions back" % stage, s1[0] == s0[0],
          str(sorted(set(s1[0].items()) ^ set(s0[0].items()))[:4]))
    check("fail %s: links back" % stage, s1[1] == s0[1] and wiring(t) == w0)
    check("fail %s: earlier snapshot kept" % stage, t.get(A.SNAP) == prev_snap)
    check("fail %s: earlier restore still works" % stage, A.restore_tree(t) == "full")

# ---- 5. reroutes wired into a loop must not hang the labelling -----------------------
t = group("sf_loop")
r1, r2, r3 = N(t, "NodeReroute"), N(t, "NodeReroute"), N(t, "NodeReroute")
for r in (r1, r2, r3):
    r[A.AUTO] = 1
L(t, r1, 0, r2, 0); L(t, r2, 0, r3, 0); L(t, r3, 0, r1, 0)
m = N(t, "ShaderNodeMath"); L(t, r2, 0, m, 0)
check("loop: labels return", LB.label_long_links(t, 100.0) == 0)
check("loop: source lookup returns", LB._link_source(r1) == (None, None))
c = A.connectivity(t)                              # and so must the guard
check("loop: connectivity returns", ("Math", 0) in c)

for f in fails:
    print("SFFAIL", f)
print("SFTEST %s fails=%d" % (bpy.app.version_string, len(fails)))
