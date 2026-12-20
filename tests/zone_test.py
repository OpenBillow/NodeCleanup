"""blender -b --python zone_test.py : arranging and merging geometry-node zones
(Repeat, For Each Element, Simulation, nested) must not change the result.

For each tree and each option set: the evaluated mesh, the wiring and the
validity of every link stay the same, every zone's input is left of its
output, and no node outside a zone lands inside the zone's box."""
import sys, os
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import bpy
from node_cleanup import arrange as A, dedupe, labels as LB

fails = []
info = []


def check(name, cond, extra=""):
    if not cond:
        fails.append("%s %s" % (name, extra))


HAS_REPEAT = hasattr(bpy.types, "GeometryNodeRepeatInput")
if not hasattr(bpy.types, "GeometryNodeSimulationInput"):
    print("ZNTEST %s no zones in this version" % bpy.app.version_string)
    sys.exit(0)

HAS_FOREACH = hasattr(bpy.types, "GeometryNodeForeachGeometryElementInput")


def new_group(name):
    g = bpy.data.node_groups.new(name, "GeometryNodeTree")
    if hasattr(g, "interface"):
        g.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    else:
        g.outputs.new("NodeSocketGeometry", "Geometry")
    return g


def N(g, idn, **kw):
    n = g.nodes.new(idn)
    for k, v in kw.items():
        setattr(n, k, v)
    return n


def sock(coll, name, enabled_only=True):
    return next(s for s in coll if s.name == name and (s.enabled or not enabled_only))


def L(g, a, out, b, inp):
    o = a.outputs[out] if isinstance(out, int) else sock(a.outputs, out)
    i = b.inputs[inp] if isinstance(inp, int) else sock(b.inputs, inp)
    return g.links.new(o, i)


def zone(g, kind):
    zi, zo = N(g, "GeometryNode%sInput" % kind), N(g, "GeometryNode%sOutput" % kind)
    zi.pair_with_output(zo)
    return zi, zo


def repeat_tree():
    g = new_group("zn_repeat")
    go = N(g, "NodeGroupOutput")
    cube = N(g, "GeometryNodeMeshCube")
    zi, zo = zone(g, "Repeat")
    zi.inputs["Iterations"].default_value = 3
    L(g, cube, 0, zi, "Geometry")
    # inside: move up by (iteration + 1) * 0.5, using a Position node
    tr = N(g, "GeometryNodeSetPosition")
    pos_in = N(g, "GeometryNodeInputPosition")
    add = N(g, "ShaderNodeVectorMath", operation="ADD")
    off = N(g, "ShaderNodeCombineXYZ")
    mul = N(g, "ShaderNodeMath", operation="MULTIPLY"); mul.inputs[1].default_value = 0.5
    if any(o.name == "Iteration" for o in zi.outputs):   # 4.3+
        L(g, zi, "Iteration", mul, 0)
    else:
        mul.inputs[0].default_value = 1.0
    L(g, mul, 0, off, "Z")
    L(g, pos_in, 0, add, 0); L(g, off, 0, add, 1)
    L(g, zi, "Geometry", tr, "Geometry"); L(g, add, 0, tr, "Position")
    L(g, tr, 0, zo, "Geometry")
    # outside: the same Position node again (a merge candidate across the zone border)
    pos_out = N(g, "GeometryNodeInputPosition")
    scl = N(g, "ShaderNodeVectorMath", operation="SCALE"); sock(scl.inputs, "Scale").default_value = 1.1
    sp = N(g, "GeometryNodeSetPosition")
    L(g, pos_out, 0, scl, 0); L(g, zo, "Geometry", sp, "Geometry"); L(g, scl, 0, sp, "Position")
    j = N(g, "GeometryNodeJoinGeometry")
    L(g, sp, 0, j, 0); L(g, cube, 0, j, 0); L(g, j, 0, go, 0)
    return g


def foreach_tree():
    g = new_group("zn_foreach")
    go = N(g, "NodeGroupOutput")
    line = N(g, "GeometryNodeMeshLine"); line.inputs["Count"].default_value = 4
    zi, zo = zone(g, "ForeachGeometryElement")
    L(g, line, 0, zi, "Geometry")
    # inside: a cube per point, sized by the element index, moved to the point
    cube = N(g, "GeometryNodeMeshCube")
    sz = N(g, "ShaderNodeMath", operation="MULTIPLY_ADD")
    sz.inputs[1].default_value, sz.inputs[2].default_value = 0.1, 0.2
    L(g, zi, "Index", sz, 0)
    cx = N(g, "ShaderNodeCombineXYZ")
    for k in "XYZ":
        L(g, sz, 0, cx, k)
    L(g, cx, 0, cube, "Size")
    samp = N(g, "GeometryNodeSampleIndex", data_type="FLOAT_VECTOR", domain="POINT")
    pos = N(g, "GeometryNodeInputPosition")
    L(g, line, 0, samp, "Geometry"); L(g, pos, 0, samp, "Value"); L(g, zi, "Index", samp, "Index")
    tr = N(g, "GeometryNodeTransform")
    L(g, cube, 0, tr, "Geometry"); L(g, samp, 0, tr, "Translation")
    L(g, tr, 0, zo, "Geometry")
    real = N(g, "GeometryNodeRealizeInstances")
    gen = [s for s in zo.outputs if s.type == "GEOMETRY" and s.enabled]
    g.links.new(gen[-1], real.inputs[0])     # the Generation geometry
    L(g, real, 0, go, 0)
    return g


def sim_tree():
    g = new_group("zn_sim")
    go = N(g, "NodeGroupOutput")
    ico = N(g, "GeometryNodeMeshIcoSphere")
    zi, zo = zone(g, "Simulation")
    L(g, ico, 0, zi, "Geometry")
    sp = N(g, "GeometryNodeSetPosition")
    off = N(g, "ShaderNodeCombineXYZ"); off.inputs["Z"].default_value = 0.25
    L(g, zi, "Geometry", sp, "Geometry"); L(g, off, 0, sp, "Offset")
    L(g, sp, 0, zo, "Geometry")
    L(g, zo, "Geometry", go, 0)
    return g


def nested_tree():
    g = new_group("zn_nested")
    go = N(g, "NodeGroupOutput")
    line = N(g, "GeometryNodeMeshLine"); line.inputs["Count"].default_value = 3
    fi, fo = zone(g, "ForeachGeometryElement")
    L(g, line, 0, fi, "Geometry")
    cube = N(g, "GeometryNodeMeshCube")
    ri, ro = zone(g, "Repeat")
    it = N(g, "ShaderNodeMath", operation="ADD"); it.inputs[1].default_value = 1.0
    L(g, fi, "Index", it, 0); L(g, it, 0, ri, "Iterations")
    L(g, cube, 0, ri, "Geometry")
    tr = N(g, "GeometryNodeTransform"); tr.inputs["Translation"].default_value = (0, 0, 1.2)
    L(g, ri, "Geometry", tr, "Geometry"); L(g, tr, 0, ro, "Geometry")
    j = N(g, "GeometryNodeJoinGeometry")
    L(g, ro, "Geometry", j, 0); L(g, cube, 0, j, 0)
    tr2 = N(g, "GeometryNodeTransform")
    cx = N(g, "ShaderNodeCombineXYZ"); mx = N(g, "ShaderNodeMath", operation="MULTIPLY"); mx.inputs[1].default_value = 3.0
    L(g, fi, "Index", mx, 0); L(g, mx, 0, cx, "X"); L(g, cx, 0, tr2, "Translation")
    L(g, j, 0, tr2, "Geometry"); L(g, tr2, 0, fo, "Geometry")
    real = N(g, "GeometryNodeRealizeInstances")
    gen = [s for s in fo.outputs if s.type == "GEOMETRY" and s.enabled]
    g.links.new(gen[-1], real.inputs[0]); L(g, real, 0, go, 0)
    # a frame around the inner repeat zone
    fr = N(g, "NodeFrame", label="Stack")
    for n in (ri, ro, tr):
        n.parent = fr
    return g


def evaluate(g, frames=(1,)):
    me = bpy.data.meshes.new("zn")
    ob = bpy.data.objects.new("zn", me)
    bpy.context.scene.collection.objects.link(ob)
    ob.modifiers.new("zn", "NODES").node_group = g
    out = []
    for f in range(1, max(frames) + 1):
        bpy.context.scene.frame_set(f)
        if f in frames:
            ev = ob.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
            out.append((len(ev.vertices), round(sum(v.co.x + 2 * v.co.y + 3 * v.co.z for v in ev.vertices), 3)))
    bpy.data.objects.remove(ob)
    bpy.data.meshes.remove(me)
    bpy.context.scene.frame_set(1)
    return out


def links_state(g):
    return sorted((l.from_node.name, l.from_socket.identifier, l.to_node.name, l.to_socket.identifier,
                   bool(getattr(l, "is_valid", True))) for l in g.links)


def zone_members(g):
    """{zone input name: set of node names} in Blender's sense: nodes on a path
    from the zone input to its output, plus nodes that feed only them."""
    succ, pred = {}, {}
    for l in g.links:
        succ.setdefault(l.from_node.name, set()).add(l.to_node.name)
        pred.setdefault(l.to_node.name, set()).add(l.from_node.name)

    def reach(start, nb):
        seen, stack = set(), [start]
        while stack:
            for m in nb.get(stack.pop(), ()):
                if m not in seen:
                    seen.add(m)
                    stack.append(m)
        return seen
    out = {}
    for n in g.nodes:
        po = getattr(n, "paired_output", None)
        if po is None:
            continue
        inner = reach(n.name, succ) & reach(po.name, pred)
        grown = True
        while grown:   # nodes whose every user is inside (e.g. a Position node feeding the zone)
            grown = False
            for m in [x.name for x in g.nodes]:
                if m in inner or m in (n.name, po.name):
                    continue
                users = succ.get(m, set())
                if users and users <= (inner | {po.name}) and m not in reach(po.name, succ):
                    inner.add(m)
                    grown = True
        out[n.name] = (po.name, inner)
    return out


def box(g, nm):
    n = g.nodes[nm]
    x, y = A.abs_loc(n)
    inf = A.measure(n, 1.0)
    return (x, y - inf.h, x + inf.w, y)


def overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def zone_checks(g, tag):
    for zi, (zo, inner) in zone_members(g).items():
        bi, bo = box(g, zi), box(g, zo)
        check("%s %s: input left of output" % (tag, zi), bi[2] <= bo[0], "%s %s" % (bi, bo))
        members = inner | {zi, zo}
        bx = [box(g, m) for m in members if not A.is_frame(g.nodes[m])]
        zb = (min(b[0] for b in bx), min(b[1] for b in bx), max(b[2] for b in bx), max(b[3] for b in bx))
        intruders = [n.name for n in g.nodes if n.name not in members and not A.is_frame(n)
                     and not A.is_reroute(n) and n.parent is None and overlap(box(g, n.name), zb)]
        check("%s %s: no outside node inside the zone box" % (tag, zi), not intruders, str(intruders))
        info.append("%s %s inner=%d" % (tag, zi, len(inner)))


OPTION_SETS = [
    ("plain", dict(), False),
    ("reroutes", dict(use_reroutes=True, remove_reroutes=True), False),
    ("merge+reroutes", dict(use_reroutes=True, remove_reroutes=True), True),
]
builders = [("sim", sim_tree, (1, 3))] + ([("repeat", repeat_tree, (1,))] if HAS_REPEAT else [])
if HAS_FOREACH:
    builders += [("foreach", foreach_tree, (1,)), ("nested", nested_tree, (1,))]

for name, build, frames in builders:
    for oname, opts, merge in OPTION_SETS:
        g = build()
        tag = "%s/%s" % (name, oname)
        bad0 = [l for l in g.links if not getattr(l, "is_valid", True)]
        check(tag + ": test tree valid", not bad0, str([(l.from_node.name, l.to_node.name) for l in bad0]))
        e0, c0 = evaluate(g, frames), A.connectivity(g)
        check(tag + ": test tree makes geometry", e0[0][0] > 0, str(e0))
        merged = dedupe.merge_duplicates(g) if merge else 0
        try:
            st = A.arrange_tree(g, **opts)
        except RuntimeError as e:
            check(tag + ": arrange raised", False, str(e))
            continue
        if opts.get("use_reroutes"):
            LB.label_long_links(g, 300)
        e1 = evaluate(g, frames)
        check(tag + ": same geometry", e0 == e1, "%s -> %s" % (e0, e1))
        if not merge:
            check(tag + ": same wiring", A.connectivity(g) == c0)
        bad = [(l.from_node.name, l.to_node.name) for l in g.links if not getattr(l, "is_valid", True)]
        check(tag + ": all links valid", not bad, str(bad))
        check(tag + ": no failed reroute chains", not st.get("chains_failed"), str(st))
        zone_checks(g, tag)
        if not merge:
            A.restore_tree(g)
            check(tag + ": restore keeps geometry", evaluate(g, frames) == e0)
        info.append("%s merged=%d reroutes=%d" % (tag, merged, st.get("reroutes_added", 0)))

for f in fails:
    print("ZNFAIL", f)
print("ZNTEST %s trees=%d fails=%d" % (bpy.app.version_string, len(builders), len(fails)))
