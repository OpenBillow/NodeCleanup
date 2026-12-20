"""Shared test helpers (run inside Blender)."""
import bpy
from node_cleanup import arrange as A

def dump(tree):
    nodes = {}
    info = {}
    sc = A.ui_scale(tree.nodes)
    for n in tree.nodes:
        info[n.name] = A.measure(n, sc)
    def rect(n):
        if A.is_frame(n):
            kids = [k for k in tree.nodes if k.parent == n]
            if kids and n.shrink:
                rs = [rect(k) for k in kids]
                x0 = min(r[0] for r in rs) - A.MARGIN; y0 = min(r[1] for r in rs) - A.MARGIN
                x1 = max(r[0] + r[2] for r in rs) + A.MARGIN; y1 = max(r[1] + r[3] for r in rs) + A.MARGIN
                return (x0, y0, x1 - x0, y1 - y0)
        x, y = A.abs_loc(n)
        i = info[n.name]
        if A.is_reroute(n):
            return (x - 8, -y - 8, 16, 16)
        return (x, -y, i.w, i.h)
    for n in tree.nodes:
        r = rect(n)
        anc = []
        p = n.parent
        while p: anc.append(p.name); p = p.parent
        kind = "frame" if A.is_frame(n) else "reroute" if A.is_reroute(n) else "node"
        nodes[n.name] = {"r": r, "kind": kind, "anc": anc, "label": n.label or n.name}
    links = []
    for l in tree.links:
        fr, tr = nodes[l.from_node.name]["r"], nodes[l.to_node.name]["r"]
        fi = A._sock_index(l.from_socket, l.from_node.outputs); ti = A._sock_index(l.to_socket, l.to_node.inputs)
        fy = 8 if A.is_reroute(l.from_node) else info[l.from_node.name].out_y(fi)
        ty = 8 if A.is_reroute(l.to_node) else info[l.to_node.name].in_y(ti)
        fx = fr[0] + (8 if A.is_reroute(l.from_node) else fr[2])
        tx = tr[0] + (8 if A.is_reroute(l.to_node) else 0)
        links.append([fx, fr[1] + fy, tx, tr[1] + ty, l.from_node.name, l.to_node.name])
    return {"nodes": nodes, "links": links}

def positions(tree):
    return {n.name: tuple(round(v, 3) for v in A.abs_loc(n)) for n in tree.nodes}

def links_set(tree):
    return sorted(tuple(A._link_key(l)) for l in tree.links)


def all_trees():
    t = [("MAT_" + m.name, m.node_tree) for m in bpy.data.materials if m.node_tree]
    t += [("GRP_" + g.name, g) for g in bpy.data.node_groups]
    t += [("WLD_" + w.name, w.node_tree) for w in bpy.data.worlds if w.node_tree]
    return [x for x in t if len(x[1].nodes) >= 2]


def build_synth():
    """Synthetic trees that exercise frames, reroutes, hidden nodes, multi-inputs."""
    import random
    rnd = random.Random(7)
    def scatter(t):
        for n in t.nodes:
            if n.bl_idname != "NodeFrame":
                n.location = (rnd.uniform(-300, 300), rnd.uniform(-300, 300))
    def mat(name):
        m = bpy.data.materials.new(name)
        m.use_nodes = True
        t = m.node_tree
        for n in list(t.nodes):
            t.nodes.remove(n)
        return t
    def N(t, idn, **kw):
        n = t.nodes.new(idn)
        for k, v in kw.items():
            setattr(n, k, v)
        return n
    L = lambda t, a, ai, b, bi: t.links.new(a.outputs[ai], b.inputs[bi])

    # 1. frames, nested frames, hidden node, isolated nodes, empty frame, user reroute
    t = mat("SYN_frames")
    out = N(t, "ShaderNodeOutputMaterial"); bsdf = N(t, "ShaderNodeBsdfPrincipled")
    tc = N(t, "ShaderNodeTexCoord"); mp = N(t, "ShaderNodeMapping"); nz = N(t, "ShaderNodeTexNoise")
    ramp = N(t, "ShaderNodeValToRGB"); m1 = N(t, "ShaderNodeMath"); m2 = N(t, "ShaderNodeMath", hide=True)
    m3 = N(t, "ShaderNodeMath"); rr = N(t, "NodeReroute")
    for i in range(3): N(t, "ShaderNodeValue")
    fa = N(t, "NodeFrame", label="Texture"); fb = N(t, "NodeFrame", label="Inner")
    fc = N(t, "NodeFrame", label="Roughness", label_size=40); N(t, "NodeFrame", label="Empty")
    L(t, bsdf, 0, out, 0); L(t, tc, 3, mp, 0); L(t, mp, 0, nz, 0); L(t, nz, 0, ramp, 0); L(t, ramp, 0, bsdf, 0)
    L(t, nz, 1, m1, 0); L(t, m1, 0, m2, 0); L(t, m2, 0, rr, 0); L(t, rr, 0, bsdf, 2 if len(bsdf.inputs) > 2 else 1)
    L(t, tc, 0, m3, 0); L(t, m3, 0, bsdf, 1)
    scatter(t)
    for n in (mp, nz, ramp): n.parent = fa
    fb.parent = fa; nz.parent = fb
    for n in (m1, m2): n.parent = fc

    # 2. frame lifting creates a cycle: A (in F) -> X -> B (in F)
    t = mat("SYN_cycle")
    out = N(t, "ShaderNodeOutputMaterial"); f = N(t, "NodeFrame", label="F")
    a = N(t, "ShaderNodeMath"); b = N(t, "ShaderNodeMath"); x = N(t, "ShaderNodeMath"); bs = N(t, "ShaderNodeEmission")
    L(t, a, 0, x, 0); L(t, x, 0, b, 0); L(t, b, 0, bs, 1); L(t, bs, 0, out, 0)
    scatter(t)
    a.parent = f; b.parent = f
    # frame-to-frame cycle F -> G -> F (a backward link between two frames)
    g = N(t, "NodeFrame", label="G"); c = N(t, "ShaderNodeMath")
    L(t, a, 0, c, 0); L(t, c, 0, b, 1)
    c.location = (300, -400); c.parent = g

    # 3. random DAG, 60 nodes, some frames
    t = mat("SYN_random60")
    out = N(t, "ShaderNodeOutputMaterial"); bsdf = N(t, "ShaderNodeBsdfPrincipled"); L(t, bsdf, 0, out, 0)
    ms = [N(t, "ShaderNodeMath") for _ in range(60)]
    for i, m in enumerate(ms):
        for _ in range(rnd.choice([0, 1, 1, 2])):
            j = rnd.randrange(i + 1, 61)
            if j == 60:
                L(t, m, 0, bsdf, rnd.choice([1, 2, 4, 6]))
            else:
                L(t, m, 0, ms[j], rnd.randrange(2))
    scatter(t)
    for k in range(3):
        f = N(t, "NodeFrame", label="Group %d" % k)
        for m in ms[k * 15 + 3:k * 15 + 9]:
            m.parent = f

    # 4. geometry nodes: multi-input join, long edges, user reroutes
    if hasattr(bpy.types, "GeometryNodeJoinGeometry"):
        g = bpy.data.node_groups.new("SYN_geo", "GeometryNodeTree")
        go = N(g, "NodeGroupOutput")
        if hasattr(g, "interface"):
            g.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        else:
            g.outputs.new("NodeSocketGeometry", "Geometry")
        j = N(g, "GeometryNodeJoinGeometry")
        prims = [N(g, "GeometryNodeMeshCube") for _ in range(2)] + [N(g, "GeometryNodeMeshUVSphere") for _ in range(2)]
        tr = [N(g, "GeometryNodeTransform") for _ in range(3)]
        L(g, prims[0], 0, tr[0], 0); L(g, tr[0], 0, tr[1], 0); L(g, tr[1], 0, tr[2], 0)
        L(g, tr[2], 0, j, 0)
        for p in prims[1:]:
            L(g, p, 0, j, 0)
        r1 = N(g, "NodeReroute"); r2 = N(g, "NodeReroute")
        L(g, j, 0, r1, 0); L(g, r1, 0, r2, 0); L(g, r2, 0, go, 0)
        scatter(g)


def connectivity(tree):
    """{(node, input index): [(real source node, output index), ...]} following reroutes,
    in link order. Must be identical before and after arranging."""
    def real(sock):
        n, seen = sock.node, 0
        while n.bl_idname == "NodeReroute" and n.inputs[0].is_linked and seen < 10000:
            sock = n.inputs[0].links[0].from_socket
            n = sock.node
            seen += 1
        return (n.name, [s.as_pointer() for s in n.outputs].index(sock.as_pointer()))
    out = {}
    for n in tree.nodes:
        if n.bl_idname == "NodeReroute":
            continue
        for i, s in enumerate(n.inputs):
            if s.is_linked:
                out[(n.name, i)] = [real(l.from_socket) for l in s.links]
    return out
