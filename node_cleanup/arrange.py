"""Blender side: read a node tree, run the layout, write it back.

Works on Blender 2.93+. Node.location is relative to the parent frame in every
version, so absolute positions are the sum of locations up the parent chain.
"""

import hashlib
import json

import bpy

from . import layout as _layout

AUTO = "node_cleanup_auto"          # marks reroutes this add-on created
SNAP = "node_cleanup_snapshot"      # tree id-property holding the restore data

# Node size estimates in node-space units. Headless Blender reports no node
# dimensions, so these were measured from the GUI (within about 3%).
ROW = 22.0        # socket row height
HEADER = 26.0     # header + top padding before the first output
BOTTOM = 8.0
PROP_ROW = 24.0   # a socket row that shows a value field
REROUTE = 16.0    # reroute size; its location is its centre
MARGIN = 30.0     # Blender's frame margin (1.5 * widget unit)

_base_props = None


def is_frame(n):
    return n.bl_idname == "NodeFrame"


def is_reroute(n):
    return n.bl_idname == "NodeReroute"


def abs_loc(n):
    x, y = n.location[0], n.location[1]
    p = n.parent
    while p is not None:
        x += p.location[0]
        y += p.location[1]
        p = p.parent
    return x, y


def _depth(n):
    d = 0
    p = n.parent
    while p is not None:
        d += 1
        p = p.parent
    return d


def _visible(s):
    return getattr(s, "enabled", True) and not s.hide


def _in_rows(s):
    if s.is_linked or getattr(s, "hide_value", False):
        return 1
    return 4 if s.type == "VECTOR" else 1


def _prop_rows(n):
    global _base_props
    if _base_props is None:
        _base_props = set(p.identifier for p in bpy.types.Node.bl_rna.properties)
    c = 0
    for p in n.bl_rna.properties:
        if p.identifier in _base_props or p.is_readonly:
            continue
        if p.type in {"ENUM", "BOOLEAN", "POINTER"}:
            c += 1
    return min(c, 6)


_OUT_TYPES = {"OUTPUT_MATERIAL", "OUTPUT_WORLD", "OUTPUT_LIGHT", "OUTPUT_LINESTYLE", "OUTPUT_AOV",
              "GROUP_OUTPUT", "COMPOSITE", "VIEWER", "OUTPUT_FILE", "OUTPUT", "SPLITVIEWER"}


def is_output(n):
    return n.type in _OUT_TYPES or getattr(n, "is_active_output", False) or n.bl_idname.endswith("Output")


def _is_multi(sock):
    return getattr(sock, "is_multi_input", False)


DIMS = {}   # tests only: node name -> (w, h) in pixels, stands in for node.dimensions


def _dims(n):
    d = DIMS.get(n.name)
    return d if d is not None else (n.dimensions[0], n.dimensions[1])


def ui_scale(nodes):
    r = []
    for n in nodes:
        if is_frame(n) or is_reroute(n) or n.hide or n.width <= 0:
            continue
        if _dims(n)[0] > 0:
            r.append(_dims(n)[0] / n.width)
    if not r:
        return 1.0
    r.sort()
    return r[len(r) // 2]


class Info:
    """Size and socket positions of one node, in location units, y down."""
    __slots__ = ("w", "h", "outs", "ins")

    def out_y(self, i):
        return self.outs.get(i, self.h * 0.5)

    def in_y(self, i):
        return self.ins.get(i, self.h * 0.5)


def measure(n, scale):
    inf = Info()
    inf.outs, inf.ins = {}, {}
    if is_reroute(n):
        inf.w = inf.h = REROUTE
        inf.outs[0] = inf.ins[0] = REROUTE * 0.5
        return inf
    if is_frame(n):
        inf.w, inf.h = n.width, getattr(n, "height", 100.0)
        return inf
    dw, dh = _dims(n)
    real = dw > 0 and dh > 0
    vis_out = [i for i, s in enumerate(n.outputs) if _visible(s)]
    vis_in = [i for i, s in enumerate(n.inputs) if _visible(s)]
    if n.hide:
        inf.w = dw / scale if real else min(n.width, 140.0)
        inf.h = dh / scale if real else 30.0
        for i in vis_out:
            inf.outs[i] = inf.h * 0.5
        for i in vis_in:
            inf.ins[i] = inf.h * 0.5
        return inf
    inf.w = n.width
    rows_in = [_in_rows(n.inputs[i]) for i in vis_in]
    pr = _prop_rows(n)
    est = HEADER + len(vis_out) * ROW + (pr * PROP_ROW + 4 if pr else 0) + sum(rows_in) * ROW + BOTTOM
    inf.h = dh / scale if real else est
    for k, i in enumerate(vis_out):
        inf.outs[i] = HEADER + ROW * (k + 0.5)
    below = 0.0
    for k in range(len(vis_in) - 1, -1, -1):
        below += rows_in[k] * ROW
        inf.ins[vis_in[k]] = inf.h - BOTTOM - below + ROW * 0.5
    return inf


def _sock_index(sock, coll):
    p = sock.as_pointer()
    for i, s in enumerate(coll):
        if s.as_pointer() == p:
            return i
    return -1


# Blender 5.x rebuilds reroute sockets as soon as a link changes, so a socket
# reference held across tree edits can point at freed memory. Keep (node name,
# index) instead and look the socket up right before each use.
def _out(tree, name, i):
    n = tree.nodes.get(name)
    return n.outputs[i] if n is not None and 0 <= i < len(n.outputs) else None


def _in(tree, name, i):
    n = tree.nodes.get(name)
    return n.inputs[i] if n is not None and 0 <= i < len(n.inputs) else None


def _find_link(tree, fn, fi, tn, ti):
    o, i = _out(tree, fn, fi), _in(tree, tn, ti)
    if o is None or i is None:
        return None
    p = o.as_pointer()
    for l in i.links:
        if l.from_socket.as_pointer() == p:
            return l
    return None


def _ordered_links(sock):
    """Links of a socket in creation order. For multi-input sockets Blender lists
    them newest first; multi_input_sort_id is the real order."""
    links = list(sock.links)
    if links and hasattr(links[0], "multi_input_sort_id"):
        links.sort(key=lambda l: l.multi_input_sort_id)
    elif getattr(sock, "is_multi_input", False):
        links.reverse()
    return links


def _multi_order(tree, tn, ti):
    sock = _in(tree, tn, ti)
    return [(l.from_node.name, _sock_index(l.from_socket, l.from_node.outputs),
             bool(getattr(l, "is_muted", False))) for l in _ordered_links(sock)]


def _muted(link):
    return bool(getattr(link, "is_muted", False))


def _conn_sig(conn):
    """Short fingerprint of connectivity(), kept with the restore data."""
    return hashlib.sha1(repr(sorted(conn.items())).encode("utf-8")).hexdigest()


def connectivity(tree):
    """What feeds every input, following reroutes, in link order, and whether
    that connection is muted (a muted link anywhere along a reroute chain cuts
    it). Arranging must never change this."""
    combine = {}
    for n in tree.nodes:
        if n.get("node_cleanup_bundle") == "combine":
            combine[n.get("node_cleanup_bundle_id")] = n
    # socket.links scans every link of the tree on each call (5.x): index once
    into = {}
    for l in tree.links:
        into.setdefault(l.to_socket.as_pointer(), []).append(l)

    def first(sk):
        return into[sk.as_pointer()][0]

    def links_of(sk):
        ls = into.get(sk.as_pointer(), [])
        if len(ls) < 2:
            return ls
        if not hasattr(ls[0], "multi_input_sort_id"):
            return _ordered_links(sk)
        return sorted(ls, key=lambda l: l.multi_input_sort_id)

    def real(link):
        sock, muted = link.from_socket, _muted(link)
        n, seen = sock.node, 0
        while seen < 10000:
            seen += 1
            if is_reroute(n) and n.inputs[0].is_linked:
                l = first(n.inputs[0])
            elif n.get("node_cleanup_bundle") == "separate":
                # our own bundle: look through it to what feeds the Combine side
                c = combine.get(n.get("node_cleanup_bundle_id"))
                i = _sock_index(sock, n.outputs)
                if c is None or i >= len(c.inputs) or not c.inputs[i].is_linked:
                    break
                if n.inputs[0].is_linked:
                    muted = muted or _muted(first(n.inputs[0]))
                l = first(c.inputs[i])
            else:
                break
            muted = muted or _muted(l)
            sock = l.from_socket
            n = sock.node
        return (n.name, _sock_index(sock, n.outputs), muted)
    out = {}
    for n in tree.nodes:
        if is_reroute(n) or n.get("node_cleanup_bundle"):
            continue
        for i, sk in enumerate(n.inputs):
            if sk.is_linked:
                out[(n.name, i)] = [real(l) for l in links_of(sk)]
    return out


def _rebuild_multi(tree, tn, ti, new, ops):
    """Replace all links into a multi-input socket by `new` [(node, out index,
    muted)], keeping that order. Logged as one step so Restore can put the
    original order back."""
    old = _multi_order(tree, tn, ti)
    if [tuple(x) for x in old] == [tuple(x) for x in new]:
        return
    ops.append(["multi", tn, ti, [list(x) for x in old]])
    sock = _in(tree, tn, ti)
    for l in list(sock.links):
        tree.links.remove(l)
    for fn, fi, muted in new:
        l = tree.links.new(_out(tree, fn, fi), _in(tree, tn, ti))
        if l is not None and muted and hasattr(l, "is_muted"):
            l.is_muted = True


def _link_key(l):
    return [l.from_node.name, _sock_index(l.from_socket, l.from_node.outputs),
            l.to_node.name, _sock_index(l.to_socket, l.to_node.inputs),
            bool(getattr(l, "is_muted", False))]


def _new_link(tree, out_sock, in_sock, muted, ops):
    if out_sock is None or in_sock is None:
        return None
    l = tree.links.new(out_sock, in_sock)
    if l is None:
        return None
    if muted and hasattr(l, "is_muted"):
        l.is_muted = True
    ops.append(["add_link", _link_key(l)])
    return l


def _remove_link(tree, l, ops):
    ops.append(["rm_link", _link_key(l)])
    tree.links.remove(l)


def _node_state(n):
    return {"name": n.name, "abs": list(abs_loc(n)),
            "parent": n.parent.name if n.parent else None,
            "w": n.width, "h": getattr(n, "height", 0.0) if is_frame(n) else 0.0,
            "label": n.label, "auto": bool(n.get(AUTO))}


def _dissolve(tree, names, ops):
    """Remove reroutes, connecting their input straight to their outputs."""
    for nm in names:
        r = tree.nodes.get(nm)
        if r is None:
            continue
        inl = list(r.inputs[0].links)
        src = None
        if inl:
            src = (inl[0].from_node.name, _sock_index(inl[0].from_socket, inl[0].from_node.outputs))
        in_muted = bool(inl) and _muted(inl[0])   # a muted link into the reroute mutes all it feeds
        outs = [(l.to_node.name, _sock_index(l.to_socket, l.to_node.inputs), bool(getattr(l, "is_muted", False)))
                for l in r.outputs[0].links]
        for l in inl + list(r.outputs[0].links):
            ops.append(["rm_link", _link_key(l)])
        if src is not None:
            for tn, ti, muted in outs:
                if _is_multi(_in(tree, tn, ti)):
                    new = [((src[0], src[1], m or in_muted) if (fn == nm and fi == 0) else (fn, fi, m))
                           for fn, fi, m in _multi_order(tree, tn, ti)]
                    _rebuild_multi(tree, tn, ti, new, ops)
                else:
                    _new_link(tree, _out(tree, *src), _in(tree, tn, ti), muted or in_muted, ops)
        r = tree.nodes.get(nm)
        ops.append(["rm_node", _node_state(r)])
        tree.nodes.remove(r)


def _upstream(n):
    """Follow auto reroutes upstream to the real source node."""
    seen = 0
    while is_reroute(n) and n.get(AUTO) and n.inputs[0].is_linked and seen < 10000:
        n = n.inputs[0].links[0].from_node
        seen += 1
    return n


class _Ctx:
    pass


class _Zone:
    """A geometry-nodes zone (Repeat, For Each Element, Simulation...) laid out as
    one block, like a frame, so no outside node lands inside the box Blender
    draws around it. Not a node: it has no location of its own."""
    label, label_size, shrink = "", 20, True

    def __init__(self, zin, members):
        self.name = "\x00zone " + zin.name   # never a node name
        self.zin, self.members = zin, members
        self.frame = zin.parent                # real frame its reroutes belong to
        self.parent = None                     # set later: the enclosing zone or frame


def _zones(tree, scope):
    """Zones whose nodes can be laid out as one block. Returns {zone name: _Zone}.

    Members: the zone input and output, every node on a path between them, and
    nodes whose outputs are used only inside (a Position node feeding the loop).
    A zone is skipped (laid out as before) if it is not wholly in scope, overlaps
    another zone without nesting, or cuts across a frame."""
    if tree.bl_idname != "GeometryNodeTree":
        return {}
    succ, pred = {}, {}
    for l in tree.links:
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

    def descendants(f):
        out = []
        for n in tree.nodes:
            p = n.parent
            while p is not None and p != f:
                p = p.parent
            if p is not None and not is_frame(n):
                out.append(n.name)
        return out

    found = []
    for zi in tree.nodes:
        zo = getattr(zi, "paired_output", None)
        if zo is None or zi.name not in scope or zo.name not in scope:
            continue
        inner = reach(zi.name, succ) & reach(zo.name, pred)
        after = reach(zo.name, succ)
        grown = True
        while grown:
            grown = False
            for n in tree.nodes:
                m = n.name
                if m in inner or m in (zi.name, zo.name) or is_frame(n) or m in after:
                    continue
                users = succ.get(m, set())
                if users and users <= (inner | {zo.name}):
                    inner.add(m)
                    grown = True
        members = inner | {zi.name, zo.name}
        if not members <= scope:
            continue
        ok = True
        for m in members:   # every frame between a member and the zone's level must lie wholly inside
            p = tree.nodes[m].parent
            while ok and p is not None and p != zi.parent:
                ok = set(descendants(p)) <= members
                p = p.parent
            if not ok or (p is None and zi.parent is not None):
                ok = False
                break
        if ok:
            found.append(_Zone(zi, members))
    # keep a proper nesting: drop the smaller of two zones that overlap without nesting
    found.sort(key=lambda z: -len(z.members))
    kept = []
    for z in found:
        if all(z.members <= k.members or z.members.isdisjoint(k.members) for k in kept):
            kept.append(z)
    return {z.name: z for z in kept}


def _virtual_parents(tree, scope, zones):
    """Parent of every node, frame and zone in the layout: the innermost zone at
    the same frame level that holds it, else its real parent frame."""
    def holders(item, real_parent, names):
        cands = [z for z in zones.values() if z.zin.parent == real_parent and names <= z.members
                 and item is not z and not (isinstance(item, _Zone) and item.members == z.members)]
        return min(cands, key=lambda z: len(z.members)) if cands else real_parent

    def frame_nodes(f):
        out = set()
        for n in tree.nodes:
            p = n.parent
            while p is not None and p != f:
                p = p.parent
            if p is not None and not is_frame(n):
                out.add(n.name)
        return out

    vpar = {}
    for nm in scope:
        n = tree.nodes[nm]
        names = frame_nodes(n) if is_frame(n) else {nm}
        vpar[nm] = holders(n, n.parent, names) if names else n.parent
    for z in zones.values():
        z.parent = holders(z, z.zin.parent, z.members)
        vpar[z.name] = z.parent
    return vpar


def _lay(ctx, members, frame, is_block):
    """Lay out `members` (siblings). Returns (w, h, rel) where rel maps node
    names and dummy keys to positions relative to this block's top-left."""
    boxes, item_of, rel_of, sub, outs = {}, {}, {}, {}, []
    for m in members:
        nm = m.name
        if nm in ctx.kids:
            bw, bh, rel = _lay(ctx, ctx.kids[nm], m, True)
            ctx.block[nm] = (bw, bh)
            ox, oy = ctx.orig_block[nm]
            boxes[nm] = (bw, bh, ox, oy)
            sub[nm] = rel
            for k, xy in rel.items():
                if isinstance(k, str):
                    item_of[k] = nm
                    rel_of[k] = xy
            if any(is_output(ctx.tree.nodes[k]) for k in rel if isinstance(k, str) and k in ctx.tree.nodes):
                outs.append(nm)
        else:
            inf = ctx.info[nm]
            ox, oy = ctx.orig[nm]
            boxes[nm] = (inf.w, inf.h, ox, oy)
            if is_output(m):
                outs.append(nm)
        item_of[nm] = nm
        rel_of[nm] = (0.0, 0.0)

    edges, elinks = [], []
    for L in ctx.links:
        fn, fi, tn, ti = L[0], L[1], L[2], L[3]
        a, b = item_of.get(fn), item_of.get(tn)
        if a is None or b is None or a == b:
            continue
        pa = rel_of[fn][1] + ctx.info[fn].out_y(fi)
        pb = rel_of[tn][1] + ctx.info[tn].in_y(ti)
        edges.append((a, pa, b, pb, (fn, fi)))
        elinks.append(L)

    virtual = ()
    vlinks = []
    if is_block:
        # invisible entry (left) and exit (right) points for links that cross
        # the frame edge, so inner nodes line up with the outside world
        vin, vout = ("virtual", "in"), ("virtual", "out")
        for L in ctx.links:
            fn, fi, tn, ti = L[0], L[1], L[2], L[3]
            a, b = item_of.get(fn), item_of.get(tn)
            if a is not None and b is None and fn in ctx.info:
                edges.append((a, rel_of[fn][1] + ctx.info[fn].out_y(fi), vout, 0.0, (fn, fi)))
                vlinks.append((L, "out"))
            elif b is not None and a is None and tn in ctx.info:
                edges.append((vin, 0.0, b, rel_of[tn][1] + ctx.info[tn].in_y(ti), ("in", fn, fi)))
                vlinks.append((L, "in"))
        used = set(e[0] for e in edges) | set(e[2] for e in edges)
        virtual = [v for v in (vin, vout) if v in used]
        for v in virtual:
            boxes[v] = (0.0, 0.0, 0.0, 0.0)
        if vout in used:
            outs.append(vout)
    pos, chains, dpos, size, crossings = _layout.layout(boxes, edges, outputs=outs, virtual=virtual,
                                                        pull_left=ctx.pull_left, **ctx.params)
    ctx.crossings += crossings

    if is_block:
        top = MARGIN
        if frame.label:
            top += max(0.0, frame.label_size - 20.0)
        ox0, oy0 = MARGIN, top
    else:
        ox0, oy0 = 0.0, 0.0
    out = {}
    for item, (x, y) in pos.items():
        X, Y = x + ox0, y + oy0
        out[item] = (X, Y)
        for k, (sx, sy) in sub.get(item, {}).items():
            out[k] = (X + sx, Y + sy)
    ctx.uid += 1
    uid = ctx.uid
    for did, (cx, cy) in dpos.items():
        out[("d", uid, did)] = (cx + ox0, cy + oy0)
    for ei, chain in chains.items():
        keys = [(("d", uid, d), frame) for d in chain]
        if ei < len(elinks):
            ctx.jobs[elinks[ei]] = keys
        else:
            # the part of a link inside a frame, between the frame edge and
            # the node: its reroutes continue the outer route through the frame
            L, side = vlinks[ei - len(elinks)]
            ctx.vchains.setdefault(L, []).append((side, _vdepth(ctx, frame), keys))
    if is_block:
        return size[0] + 2 * MARGIN, size[1] + oy0 + MARGIN, out
    return size[0], size[1], out


def _vdepth(ctx, block):
    """Nesting depth of a frame or zone, counting zones (orders a link's inner routes)."""
    d, p = 0, ctx.vpar.get(block.name, block.parent)
    while p is not None and d < 1000:
        d += 1
        p = ctx.vpar.get(p.name, p.parent)
    return d


def _selection_scope(tree, selected_only):
    """Names of the nodes to arrange: all of them, or the selection plus
    everything inside selected frames."""
    if not selected_only:
        return set(n.name for n in tree.nodes)
    scope = set(n.name for n in tree.nodes if n.select)
    changed = True
    while changed:
        changed = False
        for n in tree.nodes:
            if n.name not in scope and n.parent is not None and n.parent.name in scope:
                scope.add(n.name)
                changed = True
    return scope


def _reroutes_to_dissolve(tree, scope, remove_reroutes):
    """Reroutes this add-on made last time (always rebuilt) and, optionally,
    the user's own unlabelled ones."""
    out = []
    for n in tree.nodes:
        if not is_reroute(n):
            continue
        if n.get(AUTO):
            if n.name in scope or _upstream(n).name in scope:
                out.append(n.name)
        elif remove_reroutes and n.name in scope and not n.label and n.inputs[0].is_linked:
            out.append(n.name)
    return out


def _apply_bundles(tree, scope, ops, min_links, min_span):
    """Replace the previous run's bundles with fresh ones. Returns (scope, count)."""
    from . import bundles
    if not bundles.supported(tree):
        return scope, 0
    bundles.unbundle(tree, ops, scope)
    scope = set(nm for nm in scope if nm in tree.nodes)
    n_ops = len(ops)
    count = bundles.bundle_links(tree, scope, min_links, min_span, ops)
    return scope | set(op[1] for op in ops[n_ops:] if op[0] == "add_node"), count


def _build_context(tree, scope, hgap, vgap, use_reroutes):
    """Measure the nodes and collect what the layout needs. Returns (ctx, roots),
    where roots maps a parent frame name (or None) to its direct members."""
    nodes = [tree.nodes[nm] for nm in scope]
    ctx = _Ctx()
    ctx.tree = tree
    ctx.scale = ui_scale(tree.nodes)
    ctx.info = {n.name: measure(n, ctx.scale) for n in nodes}
    ctx.pull_left = set(n.name for n in nodes if n.get("node_cleanup_bundle") == "combine")
    ctx.params = dict(hgap=hgap, vgap=vgap,
                      dummy_h=REROUTE if use_reroutes else 8.0,
                      dummy_gap=10.0 if use_reroutes else 6.0,
                      dummy_w=REROUTE, reroutes=use_reroutes)
    zones = _zones(tree, scope)
    ctx.vpar = _virtual_parents(tree, scope, zones)
    ctx.kids, roots = {}, {}
    for n in nodes + list(zones.values()):
        p = ctx.vpar[n.name]
        if p is not None and (p.name in scope or p.name in zones):
            ctx.kids.setdefault(p.name, []).append(n)
        else:
            roots.setdefault(p.name if p is not None else None, []).append(n)
    for nm in [k for k in ctx.kids if k in zones]:
        ctx.kids[nm].sort(key=lambda n: n.name)   # same order every run

    ctx.orig = {}
    for n in nodes:
        x, y = abs_loc(n)
        if is_reroute(n):
            x, y = x - REROUTE * 0.5, y + REROUTE * 0.5
        ctx.orig[n.name] = (x, -y)
    ctx.orig_block = {}

    def orig_block(nm):
        if nm in ctx.orig_block:
            return ctx.orig_block[nm]
        xs, ys = [], []
        for k in ctx.kids[nm]:
            if k.name in ctx.kids:
                bx, by = orig_block(k.name)
            else:
                bx, by = ctx.orig[k.name]
            xs.append(bx)
            ys.append(by)
        ctx.orig_block[nm] = (min(xs), min(ys))
        return ctx.orig_block[nm]

    for nm in ctx.kids:
        orig_block(nm)

    ctx.links = []
    for l in tree.links:
        fn, tn = l.from_node.name, l.to_node.name
        if fn in scope and tn in scope:
            ctx.links.append((fn, _sock_index(l.from_socket, l.from_node.outputs),
                              tn, _sock_index(l.to_socket, l.to_node.inputs)))
    ctx.links.sort()   # tree.links order changes on restore/undo; keep the layout repeatable
    ctx.block, ctx.jobs, ctx.vchains, ctx.uid, ctx.crossings = {}, {}, {}, 0, 0
    return ctx, roots


def _place_roots(ctx, roots):
    """Lay out each top-level group and shift it back to where it was (anchored on
    the active output, or the group's old top-right corner). Returns {key: (x, y)}."""
    tree = ctx.tree
    final = {}
    for pname, members in roots.items():
        frame = tree.nodes[pname] if pname is not None else None
        _, _, out = _lay(ctx, members, frame, False)
        names = [k for k in out if isinstance(k, str) and k in tree.nodes]
        anchor = None
        for k in names:
            n = tree.nodes[k]
            if getattr(n, "is_active_output", False) and not is_frame(n):
                anchor = k
                break
        if anchor is not None:
            ax, ay = ctx.orig[anchor]
            nx, ny = out[anchor]
        else:
            # keep the top-right corner of the group where it was
            leaf = [k for k in names if k not in ctx.kids]
            ax = max(ctx.orig[k][0] + ctx.info[k].w for k in leaf)
            ay = min(ctx.orig[k][1] for k in leaf)
            nx = max(out[k][0] + ctx.info[k].w for k in leaf)
            ny = min(out[k][1] for k in leaf)
        tx, ty = ax - nx, ay - ny
        for k, (x, y) in out.items():
            final[k] = (x + tx, y + ty)
    return final


class _RerouteBuilder:
    """Replaces long links by chains of reroutes at the positions the layout chose.
    Every chain is all-or-nothing: if Blender refuses part of one, everything it
    changed is rolled back and the original link stays."""

    def __init__(self, tree, ctx, final, ops):
        self.tree, self.ctx, self.final, self.ops = tree, ctx, final, ops
        self.made = {}      # layout key -> reroute name (shared between links)
        self.failed = 0

    def chain_keys(self, L):
        """Reroute keys for link L in travel order: inner chains inside the
        source's frames, the outer route, then inner chains of the target's frames."""
        inner = self.ctx.vchains.get(L, [])
        src_side = sorted([x for x in inner if x[0] == "out"], key=lambda x: -x[1])  # deepest first
        dst_side = sorted([x for x in inner if x[0] == "in"], key=lambda x: x[1])    # outermost first
        outer = self.ctx.jobs.get(L, [])
        if dst_side:   # the inner route already starts at the frame edge
            outer = [k for k in outer if not (isinstance(k[0][2], tuple) and k[0][2][:1] == ("entry",))]
        return [k for x in src_side for k in x[2]] + outer + [k for x in dst_side for k in x[2]]

    def rollback(self, n0):
        """Undo every tree change logged since ops[n0] and forget it."""
        tree, ops = self.tree, self.ops
        for op in reversed(ops[n0:]):
            if op[0] == "add_link":
                l = _find_link(tree, *op[1][:4])
                if l is not None:
                    tree.links.remove(l)
            elif op[0] == "rm_link":
                fn, fi, tn, ti, muted = op[1]
                l = tree.links.new(_out(tree, fn, fi), _in(tree, tn, ti))
                if muted and hasattr(l, "is_muted"):
                    l.is_muted = True
            elif op[0] == "add_node":
                tree.nodes.remove(tree.nodes[op[1]])
                self.final.pop(op[1], None)
                for k in [k for k, v in self.made.items() if v == op[1]]:
                    del self.made[k]
        del ops[n0:]

    def build_chain(self, fn, fi, keys, muted):
        """Link (fn, fi) through the reroutes for keys. Returns the (node, output)
        the target should be fed from, or None with nothing changed."""
        n0 = len(self.ops)
        end = self._link_through(fn, fi, keys, muted)
        if end is None:
            self.rollback(n0)
            self.failed += 1
        return end

    def _link_through(self, fn, fi, keys, muted):
        tree = self.tree
        prev = (fn, fi)
        for key, frame in keys:
            rn = self.made.get(key)
            if rn is None:
                r = tree.nodes.new("NodeReroute")
                r[AUTO] = 1
                r.select = False
                frame = getattr(frame, "frame", frame)   # a zone: its real frame
                if frame is not None:
                    r.parent = frame
                rn = r.name
                self.ops.append(["add_node", rn])
                cx, cy = self.final[key]
                self.final[rn] = (cx - REROUTE * 0.5, cy - REROUTE * 0.5)
                self.made[key] = rn
            rin = tree.nodes[rn].inputs[0]
            if rin.is_linked:
                l0 = rin.links[0]   # a shared reroute must carry this same signal, muted or not
                if (l0.from_node.name, _sock_index(l0.from_socket, l0.from_node.outputs)) != prev:
                    return None
                if _muted(l0) != bool(muted):
                    return None
            elif _new_link(tree, _out(tree, *prev), rin, muted, self.ops) is None:
                return None
            prev = (rn, 0)
        return prev

    def run(self):
        """Reroute every link that has a route. Returns the number of reroutes made."""
        tree, ops = self.tree, self.ops
        multi = {}
        for L in self.ctx.links:
            keys = self.chain_keys(L)
            if not keys:
                continue
            fn, fi, tn, ti = L
            if "Viewer" in tree.nodes[tn].bl_idname:
                # A Viewer rebuilds its sockets when its links change (5.x): relinking it through
                # reroutes would merge its inputs. Viewer links stay direct.
                continue
            in_sock = _in(tree, tn, ti)
            if in_sock is None or _out(tree, fn, fi) is None:
                continue
            if _is_multi(in_sock):
                multi.setdefault((tn, ti), {})[(fn, fi)] = keys
                continue
            link = _find_link(tree, fn, fi, tn, ti)
            if link is None:
                continue
            muted = bool(getattr(link, "is_muted", False))
            n0 = len(ops)
            _remove_link(tree, link, ops)
            end = self.build_chain(fn, fi, keys, muted)
            if end is None or _new_link(tree, _out(tree, *end), _in(tree, tn, ti), muted, ops) is None:
                # part of the chain failed: back to exactly the original link
                self.rollback(n0)
                self.failed += end is not None
        # multi-input sockets (Join Geometry...): rebuild in the original order
        for (tn, ti), jobs in multi.items():
            new = []
            for fn, fi, muted in _multi_order(tree, tn, ti):
                end = self.build_chain(fn, fi, jobs[(fn, fi)], muted) if (fn, fi) in jobs else None
                new.append(tuple(end or (fn, fi)) + (muted,))
            _rebuild_multi(tree, tn, ti, new, ops)
        return len(self.made)


def _set_abs(tree, places):
    """Move nodes to absolute positions [(node, x, y)], parents before children.
    Node.location is relative to the parent frame. All are written in one batch:
    each single location write makes Blender update the whole tree."""
    nodes = list(tree.nodes)
    loc = [0.0] * (2 * len(nodes))
    tree.nodes.foreach_get("location", loc)
    idx = {n.name: i for i, n in enumerate(nodes)}
    new_abs = {}

    def absolute(n):
        a = new_abs.get(n.name)
        if a is None:
            i = idx[n.name]
            px, py = absolute(n.parent) if n.parent is not None else (0.0, 0.0)
            a = new_abs[n.name] = (loc[2 * i] + px, loc[2 * i + 1] + py)
        return a
    for n, X, Y in places:
        px, py = absolute(n.parent) if n.parent is not None else (0.0, 0.0)
        i = idx[n.name]
        loc[2 * i], loc[2 * i + 1] = X - px, Y - py
        new_abs[n.name] = (X, Y)
    tree.nodes.foreach_set("location", loc)
    tree.update_tag()


def _write_positions(tree, ctx, final):
    """Set node locations from final (absolute, y down)."""
    names = [k for k in final if isinstance(k, str) and k in tree.nodes]
    names.sort(key=lambda k: _depth(tree.nodes[k]))
    places = []
    for nm in names:
        n = tree.nodes[nm]
        x, y = final[nm]
        X, Y = x, -y
        if is_reroute(n):
            X, Y = X + REROUTE * 0.5, Y - REROUTE * 0.5
        if nm in ctx.block and not n.shrink:
            n.width, n.height = ctx.block[nm]
        places.append((n, X, Y))
    _set_abs(tree, places)


def arrange_tree(tree, hgap=60.0, vgap=30.0, use_reroutes=False,
                 remove_reroutes=False, selected_only=False,
                 use_bundles=False, bundle_min_links=3, bundle_min_span=3):
    """Arrange one node tree. Returns a stats dict.

    Stages: pick the scope, dissolve old reroutes, bundle, measure, lay out,
    add reroutes, write positions, then verify nothing is connected differently.
    If any stage fails the tree is put back exactly as it was and RuntimeError
    is raised."""
    ops = []   # everything changed besides positions, so it can be undone
    snap_nodes = {n.name: _node_state(n) for n in tree.nodes}
    conn0 = connectivity(tree)
    previous = tree.get(SNAP)   # the last arrange's restore data

    def put_back():
        tree[SNAP] = json.dumps({"nodes": snap_nodes, "ops": ops})
        restore_tree(tree, force=True)
        if previous is not None:
            tree[SNAP] = previous

    try:
        stats = _arrange(tree, ops, hgap, vgap, use_reroutes, remove_reroutes, selected_only,
                         use_bundles, bundle_min_links, bundle_min_span)
    except Exception as e:
        put_back()
        raise RuntimeError("Arrange Nodes failed on '%s' (%s: %s); the layout was put back as it was. "
                           "Please report this tree." % (tree.name, type(e).__name__, e))
    if connectivity(tree) != conn0:
        # never leave a tree wired differently: undo everything and say so
        put_back()
        raise RuntimeError("Arrange Nodes would have changed what is connected in '%s'; "
                           "the layout was put back as it was. Please report this tree." % tree.name)
    if stats["nodes"] or ops:
        tree[SNAP] = json.dumps({"nodes": snap_nodes, "ops": ops, "conn": _conn_sig(conn0)})
    return stats


def _arrange(tree, ops, hgap, vgap, use_reroutes, remove_reroutes, selected_only,
             use_bundles, bundle_min_links, bundle_min_span):
    scope = _selection_scope(tree, selected_only)
    dissolve = _reroutes_to_dissolve(tree, scope, remove_reroutes)
    _dissolve(tree, dissolve, ops)
    scope = set(nm for nm in scope if nm in tree.nodes)
    bundled = 0
    if use_bundles:
        scope, bundled = _apply_bundles(tree, scope, ops, bundle_min_links, bundle_min_span)
    if not scope:
        return {"nodes": 0}

    ctx, roots = _build_context(tree, scope, hgap, vgap, use_reroutes)
    final = _place_roots(ctx, roots)
    builder = _RerouteBuilder(tree, ctx, final, ops)
    added = builder.run() if use_reroutes else 0
    _write_positions(tree, ctx, final)
    return {"nodes": len(scope), "reroutes_added": added, "chains_failed": builder.failed,
            "bundles": bundled, "reroutes_removed": len(dissolve), "crossings": ctx.crossings}


def has_snapshot(tree):
    return tree is not None and SNAP in tree.keys()


def restore_tree(tree, force=False):
    """Undo the last arrange on this tree (positions, reroutes, links).

    Returns "full", or "positions" when the tree has been rewired since the
    arrange: replaying the link changes would then overwrite the user's edits,
    so only the node positions go back. False if there is nothing to restore."""
    if not has_snapshot(tree):
        return False
    data = json.loads(tree[SNAP])
    names = {}
    full = force or data.get("conn") in (None, _conn_sig(connectivity(tree)))

    def N(nm):
        return tree.nodes.get(names.get(nm, nm))

    def find_link(key):
        a, b = N(key[0]), N(key[2])
        if a is None or b is None or key[1] < 0 or key[3] < 0:
            return None, None, None
        if key[1] >= len(a.outputs) or key[3] >= len(b.inputs):
            return None, None, None
        o, i = a.outputs[key[1]], b.inputs[key[3]]
        for l in i.links:
            if l.from_socket.as_pointer() == o.as_pointer():
                return l, o, i
        return None, o, i

    # inputs that get their original link back later in the replay: a Viewer there must not be
    # left unlinked in between (it would drop that socket); the new link replaces the old one
    relinked = set((op[1][2], op[1][3]) for op in data["ops"] if op[0] == "rm_link")
    for op in reversed(data["ops"] if full else []):
        kind = op[0]
        if kind == "add_link":
            tn = N(op[1][2])
            if tn is not None and "Viewer" in tn.bl_idname and (op[1][2], op[1][3]) in relinked:
                continue
            l, _, _ = find_link(op[1])
            if l is not None:
                tree.links.remove(l)
        elif kind == "rm_link":
            l, o, i = find_link(op[1])
            if l is None and o is not None:
                nl = tree.links.new(o, i)
                if op[1][4] and hasattr(nl, "is_muted"):
                    nl.is_muted = True
        elif kind == "multi":
            n = N(op[1])
            if n is not None and op[2] < len(n.inputs):
                sock = n.inputs[op[2]]
                for l in list(sock.links):
                    tree.links.remove(l)
                for fn, fi, muted in op[3]:
                    a = N(fn)
                    if a is not None and fi < len(a.outputs):
                        l = tree.links.new(a.outputs[fi], n.inputs[op[2]])
                        if l is not None and muted and hasattr(l, "is_muted"):
                            l.is_muted = True
        elif kind == "add_node":
            n = N(op[1])
            if n is not None and (is_reroute(n) or n.get("node_cleanup_bundle")):
                tree.nodes.remove(n)
        elif kind == "rm_bundle":
            st = op[1]
            r = tree.nodes.new(st["idname"])
            r.name = st["name"]
            names[st["name"]] = r.name
            r.label = st["label"]
            r["node_cleanup_bundle"] = st["role"]
            r["node_cleanup_bundle_id"] = st["key"]
            for typ, nm in st["items"]:
                r.bundle_items.new(typ, nm)
            p = N(st["parent"]) if st["parent"] else None
            if p is not None:
                r.parent = p
        elif kind == "rm_node":
            st = op[1]
            r = tree.nodes.new("NodeReroute")
            r.name = st["name"]
            names[st["name"]] = r.name
            r.label = st["label"]
            if st["auto"]:
                r[AUTO] = 1
            p = N(st["parent"]) if st["parent"] else None
            if p is not None:
                r.parent = p

    snap = data["nodes"]

    def sdepth(nm):
        d, p = 0, snap[nm]["parent"]
        while p is not None and p in snap and d < 1000:
            d += 1
            p = snap[p]["parent"]
        return d

    places = []
    for nm in sorted(snap, key=sdepth):
        n = N(nm)
        if n is None:
            continue
        if not full and is_reroute(n) and n.get(AUTO):
            continue   # a reroute from the arrange that happens to reuse an old name
        st = snap[nm]
        if is_frame(n) and not n.shrink:
            n.width, n.height = st["w"], st["h"]
        places.append((n, st["abs"][0], st["abs"][1]))
    _set_abs(tree, places)
    del tree[SNAP]
    return "full" if full else "positions"
