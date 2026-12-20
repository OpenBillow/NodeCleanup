"""Bundle long links (Blender 5.1+): when several links run a long way into the
same node, route them through Combine Bundle (next to the sources) -> one
bundle link -> Separate Bundle (next to the target).
"""

import bpy

from . import arrange

MARK = "node_cleanup_bundle"   # value: "combine" / "separate"; pair key in MARK + "_id"

_TYPES = {"VALUE": "FLOAT", "INT": "INT", "BOOLEAN": "BOOLEAN", "VECTOR": "VECTOR", "RGBA": "RGBA",
          "ROTATION": "ROTATION", "MATRIX": "MATRIX", "STRING": "STRING", "MENU": "MENU",
          "SHADER": "SHADER", "OBJECT": "OBJECT", "IMAGE": "IMAGE", "GEOMETRY": "GEOMETRY",
          "COLLECTION": "COLLECTION", "TEXTURE": "TEXTURE", "MATERIAL": "MATERIAL",
          "BUNDLE": "BUNDLE", "CLOSURE": "CLOSURE"}


def supported(tree):
    if tree is None or bpy.app.version < (5, 1, 0) or not hasattr(bpy.types, "NodeCombineBundle"):
        return False
    if tree.bl_idname in {"GeometryNodeTree", "ShaderNodeTree"}:
        return True
    return tree.bl_idname == "CompositorNodeTree" and bpy.app.version >= (5, 4, 0)


def _layers(tree):
    """Column index per node (0 = output side), longest path from the sinks."""
    succ = {}
    for l in tree.links:
        if l.from_node != l.to_node:
            succ.setdefault(l.from_node.name, set()).add(l.to_node.name)
    layer = {}
    state = {}
    for start in tree.nodes:
        if start.name in layer or arrange.is_frame(start):
            continue
        stack = [start.name]
        while stack:
            n = stack[-1]
            if state.get(n) is None:
                state[n] = 1
                for s in succ.get(n, ()):
                    if s not in layer and state.get(s) is None:
                        stack.append(s)
            else:
                stack.pop()
                if n not in layer:
                    layer[n] = 1 + max([layer.get(s, 0) for s in succ.get(n, ()) if s in layer] or [-1])
    return layer


def _ancestors(n):
    out = []
    p = n.parent
    while p is not None:
        out.append(p)
        p = p.parent
    return out


def _common_parent(nodes):
    chains = [_ancestors(n) for n in nodes]
    for p in chains[0]:
        if all(any(q == p for q in c) for c in chains[1:]):
            return p
    return None


def bundle_links(tree, scope, min_links=3, min_span=3, ops=None):
    """Bundle long links into the same target node. Returns bundles made."""
    if not supported(tree):
        return 0
    ops = [] if ops is None else ops
    layer = _layers(tree)
    groups = {}
    for l in tree.links:
        a, b = l.from_node, l.to_node
        if a.name not in scope or b.name not in scope or getattr(l, "is_muted", False):
            continue
        if not getattr(l, "is_valid", True) or getattr(l.to_socket, "is_multi_input", False):
            continue
        if b.get(MARK) or a.get(MARK) or l.from_socket.type not in _TYPES:
            continue
        if "Viewer" in b.bl_idname:   # a Viewer rebuilds its sockets when relinked
            continue
        if layer.get(a.name, 0) - layer.get(b.name, 0) < min_span:
            continue
        groups.setdefault(b.name, []).append((a.name, arrange._sock_index(l.from_socket, a.outputs),
                                              arrange._sock_index(l.to_socket, b.inputs), l.from_socket.type,
                                              l.from_socket.name))
    made = 0
    for tname in sorted(groups):
        links = groups[tname]        # (from node, out index, target in index, type, name)
        sources = []                 # one bundle item per source socket
        for fn, fi, ti, typ, nm in sorted(links, key=lambda x: x[2]):   # target socket order
            if not any(s[0] == fn and s[1] == fi for s in sources):
                sources.append((fn, fi, typ, nm))
        if len(sources) < min_links:
            continue
        target = tree.nodes[tname]
        comb = tree.nodes.new("NodeCombineBundle")
        sep = tree.nodes.new("NodeSeparateBundle")
        cname, sname = comb.name, sep.name
        key = "%s/%d" % (tname, made)
        for n, role in ((comb, "combine"), (sep, "separate")):
            n[MARK] = role
            n[MARK + "_id"] = key
            n.select = False
            n.label = "Bundle"
            ops.append(["add_node", n.name])
        p = _common_parent([tree.nodes[s[0]] for s in sources] + [target])
        if p is not None:
            comb.parent = p
        if target.parent is not None:
            sep.parent = target.parent
        used = set()
        for fn, fi, typ, nm in sources:
            name = nm or "Value"
            while name in used:
                name += "_"
            used.add(name)
            tree.nodes[cname].bundle_items.new(_TYPES[typ], name)
            tree.nodes[sname].bundle_items.new(_TYPES[typ], name)
        arrange._new_link(tree, arrange._out(tree, cname, 0), arrange._in(tree, sname, 0), False, ops)
        for i, (fn, fi, typ, nm) in enumerate(sources):
            arrange._new_link(tree, arrange._out(tree, fn, fi), arrange._in(tree, cname, i), False, ops)
        for fn, fi, ti, typ, nm in links:
            i = next(k for k, s in enumerate(sources) if s[0] == fn and s[1] == fi)
            l = arrange._find_link(tree, fn, fi, tname, ti)
            if l is not None:
                arrange._remove_link(tree, l, ops)
            arrange._new_link(tree, arrange._out(tree, sname, i), arrange._in(tree, tname, ti), False, ops)
        made += 1
    return made


def unbundle(tree, ops=None, scope=None):
    """Remove bundles this add-on made, reconnecting the original links."""
    ops = [] if ops is None else ops
    pairs = {}
    for n in tree.nodes:
        if n.get(MARK) and (scope is None or n.name in scope):
            pairs.setdefault(n.get(MARK + "_id"), {})[n.get(MARK)] = n.name
    count = 0
    for key, d in pairs.items():
        comb = tree.nodes.get(d.get("combine", ""))
        sep = tree.nodes.get(d.get("separate", ""))
        if comb is None or sep is None:
            continue
        cname, sname = comb.name, sep.name
        for i in range(len(sep.outputs)):
            if sep.outputs[i].bl_idname == "NodeSocketVirtual" or i >= len(comb.inputs):
                continue
            src = None
            if comb.inputs[i].is_linked:
                l0 = comb.inputs[i].links[0]
                src = (l0.from_node.name, arrange._sock_index(l0.from_socket, l0.from_node.outputs))
            targets = [(l.to_node.name, arrange._sock_index(l.to_socket, l.to_node.inputs))
                       for l in tree.nodes[sname].outputs[i].links]
            for tn, ti in targets:
                l = arrange._find_link(tree, sname, i, tn, ti)
                if l is not None:
                    arrange._remove_link(tree, l, ops)
                if src is not None:
                    arrange._new_link(tree, arrange._out(tree, *src), arrange._in(tree, tn, ti), False, ops)
        comb, sep = tree.nodes[cname], tree.nodes[sname]
        for n in (comb, sep):
            for s in list(n.inputs) + list(n.outputs):
                for l in list(s.links):
                    arrange._remove_link(tree, l, ops)
            st = arrange._node_state(n)
            st.update(idname=n.bl_idname, role=n.get(MARK), key=n.get(MARK + "_id"),
                      items=[[_TYPES.get(s.type, "FLOAT"), s.name] for s in
                             (n.inputs if n.get(MARK) == "combine" else n.outputs)
                             if s.bl_idname not in ("NodeSocketVirtual", "NodeSocketBundle")])
            ops.append(["rm_bundle", st])
            tree.nodes.remove(n)
        count += 1
    return count


def is_combine(n):
    return n.get(MARK) == "combine"
