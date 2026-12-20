"""blender -b --python dedupe_test.py : merge-duplicates correctness checks."""
import sys, os
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import bpy
from node_cleanup import dedupe

fails = []


def check(name, cond, info=""):
    if not cond:
        fails.append("%s %s" % (name, info))


def N(t, idn, **kw):
    n = t.nodes.new(idn)
    for k, v in kw.items():
        setattr(n, k, v)
    return n


L = lambda t, a, ai, b, bi: t.links.new(a.outputs[ai], b.inputs[bi])

# ---- shader: chain merge, reroute-fed duplicate, different values kept -------
m = bpy.data.materials.new("dd")
m.use_nodes = True
t = m.node_tree
for n in list(t.nodes):
    t.nodes.remove(n)
out = N(t, "ShaderNodeOutputMaterial"); bsdf = N(t, "ShaderNodeBsdfPrincipled"); L(t, bsdf, 0, out, 0)
tc1, tc2 = N(t, "ShaderNodeTexCoord"), N(t, "ShaderNodeTexCoord")
mp1, mp2 = N(t, "ShaderNodeMapping"), N(t, "ShaderNodeMapping")
nz1, nz2 = N(t, "ShaderNodeTexNoise"), N(t, "ShaderNodeTexNoise")
nz3 = N(t, "ShaderNodeTexNoise"); nz3.inputs["Scale"].default_value = 9.0
L(t, tc1, 3, mp1, 0); L(t, tc2, 3, mp2, 0); L(t, mp1, 0, nz1, 0); L(t, mp2, 0, nz2, 0); L(t, mp1, 0, nz3, 0)
r1, r2 = N(t, "ShaderNodeValToRGB"), N(t, "ShaderNodeValToRGB")
r3 = N(t, "ShaderNodeValToRGB"); r3.color_ramp.elements[1].position = 0.5
L(t, nz1, 0, r1, 0); L(t, nz2, 0, r2, 0); L(t, nz1, 0, r3, 0)
mix = N(t, "ShaderNodeMath"); L(t, r1, 0, mix, 0); L(t, r2, 0, mix, 1); L(t, mix, 0, bsdf, 1)
L(t, r3, 0, bsdf, 2)
rr = N(t, "NodeReroute"); L(t, nz1, 1, rr, 0)
ma, mb = N(t, "ShaderNodeMath"), N(t, "ShaderNodeMath")
L(t, rr, 0, ma, 0); L(t, nz2, 1, mb, 0)     # same source, one via reroute
mc = N(t, "ShaderNodeMath"); mc.inputs[1].default_value = 3.0; L(t, nz1, 1, mc, 0)
L(t, ma, 0, bsdf, 4); L(t, mb, 0, bsdf, 6); L(t, mc, 0, bsdf, 7)
before = len(t.nodes)
removed = dedupe.merge_duplicates(t)
# expect: tc2, mp2, nz2, r2, mb  (r3, nz3, mc differ; reroute kept)
check("shader removed", removed == 5, "got %d" % removed)
check("shader kept r3", r3.name in t.nodes)
check("shader mix inputs", mix.inputs[0].links[0].from_node == mix.inputs[1].links[0].from_node)
check("shader second pass no-op", dedupe.merge_duplicates(t) == 0)

# ---- group nodes with same group + same inputs ----------------------------------
g = bpy.data.node_groups.new("sub", "ShaderNodeTree")
t2 = bpy.data.materials.new("dd2"); t2.use_nodes = True; t2 = t2.node_tree
ga, gb = N(t2, "ShaderNodeGroup"), N(t2, "ShaderNodeGroup")
ga.node_tree = g; gb.node_tree = g
gc = N(t2, "ShaderNodeGroup")
check("group nodes", dedupe.merge_duplicates(t2) == 1)

# ---- geometry nodes: evaluate before/after ----------------------------------------
if hasattr(bpy.types, "GeometryNodeJoinGeometry"):
    def geo_group(name):
        g = bpy.data.node_groups.new(name, "GeometryNodeTree")
        if hasattr(g, "interface"):
            g.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        else:
            g.outputs.new("NodeSocketGeometry", "Geometry")
        return g

    def evaluate(g):
        me = bpy.data.meshes.new("m")
        ob = bpy.data.objects.new("o", me)
        bpy.context.scene.collection.objects.link(ob)
        mod = ob.modifiers.new("gn", "NODES")
        mod.node_group = g
        dg = bpy.context.evaluated_depsgraph_get()
        ev = ob.evaluated_get(dg).data
        res = (len(ev.vertices), round(sum(v.co.x + 2 * v.co.y + 3 * v.co.z for v in ev.vertices), 3))
        bpy.data.objects.remove(ob)
        return res

    g = geo_group("dd_geo")
    go = N(g, "NodeGroupOutput")
    j = N(g, "GeometryNodeJoinGeometry")
    c1, c2 = N(g, "GeometryNodeMeshCube"), N(g, "GeometryNodeMeshCube")   # both straight into Join
    c3, c4 = N(g, "GeometryNodeMeshCube"), N(g, "GeometryNodeMeshCube")
    ta, tb = N(g, "GeometryNodeTransform"), N(g, "GeometryNodeTransform")
    tb.inputs["Translation"].default_value = (3, 0, 0)
    t1, t2_ = N(g, "GeometryNodeTransform"), N(g, "GeometryNodeTransform")  # identical, both into Join
    c5 = N(g, "GeometryNodeMeshCube")
    sph = N(g, "GeometryNodeMeshUVSphere")
    L(g, sph, 0, j, 0); L(g, c1, 0, j, 0); L(g, c3, 0, ta, 0); L(g, c4, 0, tb, 0)
    L(g, ta, 0, j, 0); L(g, c2, 0, j, 0); L(g, tb, 0, j, 0)
    L(g, c5, 0, t1, 0); L(g, c5, 0, t2_, 0); L(g, t1, 0, j, 0); L(g, t2_, 0, j, 0)
    L(g, j, 0, go, 0)
    e0 = evaluate(g)
    from node_cleanup import arrange as AR
    def real_order():
        out = []
        for l in AR._ordered_links(j.inputs[0]):
            n = l.from_node
            out.append(n.bl_idname + ":" + ",".join("%.2f" % x for x in n.inputs["Translation"].default_value)
                       if n.bl_idname == "GeometryNodeTransform" else n.bl_idname)
        return out
    order0 = real_order()
    removed = dedupe.merge_duplicates(g)
    e1 = evaluate(g)
    order1 = real_order()
    check("geo result unchanged", e0 == e1, "%s vs %s" % (e0, e1))
    check("geo join order", order0 == order1, "%s vs %s" % (order0, order1))
    check("geo join inputs kept", len(j.inputs[0].links) == 7, "got %d" % len(j.inputs[0].links))
    check("geo removed some", removed >= 2, "got %d" % removed)

# ---- nodes that keep their value on the output socket (Value, RGB) -------------------
def sgroup(name):
    return bpy.data.node_groups.new(name, "ShaderNodeTree")


t = sgroup("dd_values")
v1, v2, v3 = N(t, "ShaderNodeValue"), N(t, "ShaderNodeValue"), N(t, "ShaderNodeValue")
v1.outputs[0].default_value, v2.outputs[0].default_value, v3.outputs[0].default_value = 2.0, 5.0, 2.0
c1, c2 = N(t, "ShaderNodeRGB"), N(t, "ShaderNodeRGB")
c1.outputs[0].default_value, c2.outputs[0].default_value = (1, 0, 0, 1), (0, 1, 0, 1)
e1, e2 = N(t, "ShaderNodeEmission"), N(t, "ShaderNodeEmission")
L(t, c1, 0, e1, 0); L(t, c2, 0, e2, 0); L(t, v1, 0, e1, 1); L(t, v2, 0, e2, 1)
ma = N(t, "ShaderNodeMath"); L(t, v1, 0, ma, 0); L(t, v3, 0, ma, 1)
removed = dedupe.merge_duplicates(t)
check("values: only the equal Value merged", removed == 1, "got %d" % removed)
check("values: 2.0 and 5.0 kept apart", e1.inputs[1].links[0].from_node != e2.inputs[1].links[0].from_node)
check("values: 5.0 still feeds its node", abs(e2.inputs[1].links[0].from_node.outputs[0].default_value - 5.0) < 1e-6)
check("values: red and green kept apart", e1.inputs[0].links[0].from_node != e2.inputs[0].links[0].from_node)
check("values: equal ones share a node", ma.inputs[0].links[0].from_node == ma.inputs[1].links[0].from_node)

# ---- animated nodes are never merged, whichever role they would play -----------------
t = sgroup("dd_anim")
a, b, c, d = [N(t, "ShaderNodeMath") for _ in range(4)]
o1, o2 = N(t, "ShaderNodeMath"), N(t, "ShaderNodeMath")
o2.operation = "MULTIPLY"
L(t, a, 0, o1, 0); L(t, b, 0, o1, 1); L(t, c, 0, o2, 0); L(t, d, 0, o2, 1)
for n in (a, b, c, d):
    n.inputs[0].default_value = 0.5
a.name = 'Key "quoted"'                    # the node created first: would be the keeper
a.inputs[0].keyframe_insert("default_value", frame=1)
a.inputs[0].default_value = 9.0
a.inputs[0].keyframe_insert("default_value", frame=50)
a.inputs[0].default_value = 0.5            # the value shown on frame 1
drv = d.inputs[0].driver_add("default_value")   # the node created last: would be the duplicate
drv.driver.expression = "frame"
d.inputs[0].default_value = 0.5
names = set(n.name for n in t.nodes)
found = dedupe.animated_nodes(t)
check("anim: found keyframed and driven", found == {a.name, d.name}, str(sorted(found)))
removed = dedupe.merge_duplicates(t)
# b and c are plain and equal, so they merge; a and d must survive
check("anim: keyframed and driven kept", a.name in t.nodes and d.name in t.nodes and removed == 1,
      "removed %d, lost %s" % (removed, sorted(names - set(n.name for n in t.nodes))))
check("anim: fcurve and driver still resolve",
      len(o1.inputs[0].links) == 1 and o1.inputs[0].links[0].from_node.name == 'Key "quoted"'
      and len(t.animation_data.drivers) == 1)
t.animation_data_clear()
check("anim: merged once the animation is gone", dedupe.merge_duplicates(t) == 2)

# ---- a muted link before a reroute makes the input different -------------------------
if hasattr(bpy.types.NodeLink, "is_muted"):
    t = sgroup("dd_muted")
    src = N(t, "ShaderNodeValue")
    rr = N(t, "NodeReroute")
    x, y = N(t, "ShaderNodeMath"), N(t, "ShaderNodeMath")
    L(t, src, 0, rr, 0).is_muted = True
    L(t, rr, 0, x, 0); L(t, src, 0, y, 0)
    check("muted: cut input is not a duplicate of a live one", dedupe.merge_duplicates(t) == 0)
    rr.inputs[0].links[0].is_muted = False
    check("muted: merged once live again", dedupe.merge_duplicates(t) == 1)

# ---- add-on tree types are left alone -------------------------------------------------
class _FakeTree:
    bl_idname = "SomeAddonTreeType"
    nodes = ()
    links = ()


check("addon tree: not supported", not dedupe.supported(_FakeTree()) and dedupe.merge_duplicates(_FakeTree()) == 0)
check("builtin tree: supported", dedupe.supported(t) and not dedupe.supported(None))

for f in fails:
    print("DDFAIL", f)
print("DDTEST %s fails=%d" % (bpy.app.version_string, len(fails)))
