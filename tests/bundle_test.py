"""blender -b --python bundle_test.py : bundling keeps results identical (5.1+)."""
import sys, os
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
import bpy
from node_cleanup import arrange as A, bundles as B
from common import links_set, positions, dump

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
OPTS = dict(use_bundles=True, bundle_min_links=3, bundle_min_span=3)


def roundtrip(t, label, measure):
    """arrange+bundle, compare result; unbundle and restore give original links."""
    l0, r0 = links_set(t), measure()
    st = A.arrange_tree(t, **OPTS)
    r1 = measure()
    check(label + " bundled", st.get("bundles", 0) >= 1, str(st))
    check(label + " result same", r0 == r1, "%s vs %s" % (r0, r1))
    pA = positions(t)
    A.restore_tree(t)
    check(label + " restore links", links_set(t) == l0)
    check(label + " restore removed bundles", not any(n.get(B.MARK) for n in t.nodes))
    A.arrange_tree(t, **OPTS)
    lA, pA = links_set(t), positions(t)
    A.arrange_tree(t, **OPTS)
    pB = positions(t)
    check(label + " rerun stable", len(pA) == len(pB) and all(
        max(abs(a - b) for a, b in zip(pA[k], pB[k])) < 1 for k in pA if k in pB), "")
    A.restore_tree(t)   # undoes only the last run: back to the bundled state
    check(label + " restore after rerun", links_set(t) == lA)
    A.arrange_tree(t, **OPTS)
    B.unbundle(t)
    check(label + " unbundle links", links_set(t) == l0)
    check(label + " unbundle result", measure() == r0)


if not B.supported(bpy.data.node_groups.new("probe", "GeometryNodeTree")):
    g = bpy.data.node_groups.new("x", "ShaderNodeTree")
    st = A.arrange_tree(g, **OPTS)
    print("BUTEST %s unsupported, arrange ok" % bpy.app.version_string)
    sys.exit(0)

# ---- geometry nodes: values and fields ---------------------------------------------
g = bpy.data.node_groups.new("bgeo", "GeometryNodeTree")
g.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
go = N(g, "NodeGroupOutput")
cube = N(g, "GeometryNodeMeshCube")
v = [N(g, "ShaderNodeValue") for _ in range(3)]
for i, n in enumerate(v):
    n.outputs[0].default_value = 0.5 + i
ca, cb = N(g, "ShaderNodeCombineXYZ"), N(g, "ShaderNodeCombineXYZ")
for i in range(3):
    L(g, v[i], 0, ca, i)
    L(g, v[i], 0, cb, i)
L(g, ca, 0, cube, 0)
pos = N(g, "GeometryNodeInputPosition"); sep = N(g, "ShaderNodeSeparateXYZ"); L(g, pos, 0, sep, 0)
c1, c2 = N(g, "ShaderNodeCombineXYZ"), N(g, "ShaderNodeCombineXYZ")
for i in range(3):
    L(g, sep, i, c1, (i + 1) % 3)
    L(g, sep, i, c2, i)
sp1 = N(g, "GeometryNodeSetPosition"); L(g, cube, 0, sp1, 0); L(g, c1, 0, sp1, 3)
prev = sp1
for _ in range(4):
    tr = N(g, "GeometryNodeTransform")
    tr.inputs["Translation"].default_value = (0.1, 0.2, 0.3)
    L(g, prev, 0, tr, 0)
    prev = tr
sp2 = N(g, "GeometryNodeSetPosition"); L(g, prev, 0, sp2, 0); L(g, c2, 0, sp2, 3)
tr2 = N(g, "GeometryNodeTransform"); L(g, sp2, 0, tr2, 0); L(g, cb, 0, tr2, "Scale" and 3)
L(g, tr2, 0, go, 0)

me = bpy.data.meshes.new("m")
ob = bpy.data.objects.new("o", me)
bpy.context.scene.collection.objects.link(ob)
mod = ob.modifiers.new("gn", "NODES")
mod.node_group = g


def geo_measure():
    ob.update_tag()
    dg = bpy.context.evaluated_depsgraph_get()
    ev = ob.evaluated_get(dg).data
    return (len(ev.vertices), round(sum(v.co.x + 2 * v.co.y + 3 * v.co.z for v in ev.vertices), 4))


check("geo non-empty", geo_measure()[0] > 0, str(geo_measure()))
roundtrip(g, "geo", geo_measure)
if os.environ.get("NC_DUMP"):
    import json
    A.arrange_tree(g)
    d0 = dump(g)
    A.arrange_tree(g, **OPTS)
    json.dump({"GEO_bundles": {"before": d0, "after": dump(g), "secs": 0, "restore_ok": True}},
              open(os.environ["NC_DUMP"], "w"))
    B.unbundle(g)
bpy.data.objects.remove(ob)

# ---- shader: tiny Cycles render --------------------------------------------------------
m = bpy.data.materials.new("bsh")
m.use_nodes = True
t = m.node_tree
for n in list(t.nodes):
    t.nodes.remove(n)
out = N(t, "ShaderNodeOutputMaterial"); bsdf = N(t, "ShaderNodeBsdfPrincipled"); L(t, bsdf, 0, out, 0)
tc = N(t, "ShaderNodeTexCoord"); mp = N(t, "ShaderNodeMapping"); nz = N(t, "ShaderNodeTexNoise")
L(t, tc, 3, mp, 0); L(t, mp, 0, nz, 0)
prev = nz
for i in range(4):
    mm = N(t, "ShaderNodeMath", operation="MULTIPLY")
    mm.inputs[1].default_value = 0.9
    L(t, prev, 0, mm, 0)
    prev = mm
L(t, prev, 0, bsdf, "Roughness")
L(t, nz, 1, bsdf, "Base Color")
L(t, nz, 0, bsdf, "Metallic")
L(t, mp, 0, bsdf, "Emission Color")
bsdf.inputs["Emission Strength"].default_value = 1.0

sc = bpy.context.scene
bpy.ops.mesh.primitive_plane_add(size=2)
plane = bpy.context.active_object
plane.data.materials.append(m)
cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
sc.collection.objects.link(cam)
cam.location = (0, 0, 3)
sc.camera = cam
sc.render.engine = "CYCLES"
sc.cycles.device = "CPU"
sc.cycles.samples = 4
sc.cycles.use_denoising = False
sc.cycles.time_limit = 0
sc.render.resolution_x = sc.render.resolution_y = 32
sc.render.resolution_percentage = 100
img_path = os.path.join(os.environ.get("NC_TMP", "/tmp"), "nc_bundle_test.png")
sc.render.filepath = img_path
sc.render.image_settings.file_format = "PNG"


def render_measure():
    bpy.ops.render.render(write_still=True)
    im = bpy.data.images.load(img_path, check_existing=False)
    px = list(im.pixels)
    bpy.data.images.remove(im)
    return round(sum(px), 3)


roundtrip(t, "shader", render_measure)

for f in fails:
    print("BUFAIL", f)
print("BUTEST %s fails=%d" % (bpy.app.version_string, len(fails)))
