"""Merge duplicate nodes: same type, same settings, same unlinked input values
and the same inputs. Works on any node tree, Blender 2.80+.

Nodes are compared in dependency order, so identical chains collapse in one
pass. A node is never merged if that would change the result: outputs,
viewers, group inputs/outputs, zones, bakes and gizmos are skipped, and so is
a pair that both feed the same multi-input socket (Join Geometry would lose an
input).
"""

import re

import bpy

from . import arrange

_base_props = None

# never merged (side effects, UI state, paired zones, layout aids)
_SKIP_IDNAMES = {"NodeFrame", "NodeReroute", "NodeGroupInput", "NodeGroupOutput"}
_SKIP_WORDS = ("Output", "Viewer", "Bake", "Gizmo", "Simulation", "Repeat", "ForeachGeometryElement",
               "Closure", "Warning", "Composite", "Script")

# Merging is only offered on Blender's own tree types. Add-on trees (Sverchok,
# Animation Nodes...) can have nodes with side effects that the skip list
# above knows nothing about.
_TREE_TYPES = {"ShaderNodeTree", "GeometryNodeTree", "CompositorNodeTree", "TextureNodeTree"}


def supported(tree):
    return tree is not None and tree.bl_idname in _TREE_TYPES


def _skip(n):
    if n.bl_idname in _SKIP_IDNAMES or arrange.is_output(n):
        return True
    if hasattr(n, "paired_output") or hasattr(n, "paired_input"):
        return True
    return any(w in n.bl_idname for w in _SKIP_WORDS)


def _plain(v):
    if isinstance(v, bpy.types.ID):
        return ("id", v.as_pointer())
    if isinstance(v, (bool, int, float, str)) or v is None:
        return v
    try:
        return tuple(_plain(x) for x in v)
    except TypeError:
        return repr(v)


def _struct(obj, depth):
    """Comparable value of an RNA struct (node settings, color ramp, curves)."""
    out = []
    for p in obj.bl_rna.properties:
        ident = p.identifier
        if ident == "rna_type":
            continue
        try:
            v = getattr(obj, ident)
        except Exception:
            continue
        if p.type == "POINTER":
            if v is None:
                out.append((ident, None))
            elif isinstance(v, bpy.types.ID):
                out.append((ident, ("id", v.as_pointer())))
            elif isinstance(v, (bpy.types.Node, bpy.types.NodeSocket)):
                out.append((ident, ("ref", v.as_pointer())))
            elif depth < 4:
                out.append((ident, _struct(v, depth + 1)))
        elif p.type == "COLLECTION":
            if depth < 4:
                out.append((ident, tuple(_struct(e, depth + 1) for e in v)))
        else:
            out.append((ident, _plain(v)))
    return tuple(out)


def _settings(n):
    global _base_props
    if _base_props is None:
        _base_props = set(p.identifier for p in bpy.types.Node.bl_rna.properties)
    out = [("mute", n.mute)]
    for p in n.bl_rna.properties:
        ident = p.identifier
        if ident in _base_props:
            continue
        try:
            v = getattr(n, ident)
        except Exception:
            continue
        if p.type == "POINTER":
            if v is None or isinstance(v, bpy.types.ID):
                out.append((ident, _plain(v)))
            elif isinstance(v, (bpy.types.Node, bpy.types.NodeSocket)):
                out.append((ident, ("ref", v.as_pointer())))
            else:
                out.append((ident, _struct(v, 1)))
        elif p.type == "COLLECTION":
            out.append((ident, tuple(_struct(e, 1) for e in v)))
        else:
            out.append((ident, _plain(v)))
    return tuple(out)


def _real_source(link):
    """Follow reroutes upstream from `link` to the socket that really drives
    it. Returns (socket, muted): a muted link anywhere on the way cuts the
    whole connection."""
    sock, muted, seen = link.from_socket, bool(getattr(link, "is_muted", False)), 0
    while sock.node.bl_idname == "NodeReroute" and sock.node.inputs[0].is_linked and seen < 10000:
        l = sock.node.inputs[0].links[0]
        muted = muted or bool(getattr(l, "is_muted", False))
        sock = l.from_socket
        seen += 1
    return sock, muted


_NODE_PATH = re.compile(r'^nodes\["((?:[^"\\]|\\.)*)"\]')


def _action_fcurves(action):
    if hasattr(action, "layers"):          # layered actions (4.4+)
        for layer in action.layers:
            for strip in layer.strips:
                for bag in getattr(strip, "channelbags", ()):
                    for fc in bag.fcurves:
                        yield fc
    elif hasattr(action, "fcurves"):
        for fc in action.fcurves:
            yield fc


def animated_nodes(tree):
    """Names of the nodes that have keyframes or drivers. They are never
    merged: two nodes can hold the same value on this frame and differ on the
    next, and removing one would orphan its animation."""
    ad = getattr(tree, "animation_data", None)
    if ad is None:
        return set()
    curves = list(ad.drivers)
    actions = [ad.action] if ad.action is not None else []
    for track in ad.nla_tracks:
        actions += [st.action for st in track.strips if st.action is not None]
    for a in actions:
        curves += list(_action_fcurves(a))
    unescape = getattr(bpy.utils, "unescape_identifier",
                       lambda x: x.replace('\\"', '"').replace("\\\\", "\\"))
    out = set()
    for fc in curves:
        m = _NODE_PATH.match(fc.data_path)
        if m:
            out.add(unescape(m.group(1)))
    return out


def _topo(tree):
    nodes = list(tree.nodes)
    deps = {n.as_pointer(): set() for n in nodes}
    users = {n.as_pointer(): [] for n in nodes}
    for l in tree.links:
        a, b = l.from_node.as_pointer(), l.to_node.as_pointer()
        if a != b and a not in deps[b]:
            deps[b].add(a)
            users[a].append(b)
    by_ptr = {n.as_pointer(): n for n in nodes}
    left = {k: len(v) for k, v in deps.items()}
    queue = sorted([k for k, c in left.items() if c == 0], key=lambda k: by_ptr[k].name)
    order = []
    while queue:
        k = queue.pop(0)
        order.append(by_ptr[k])
        for u in users[k]:
            left[u] -= 1
            if left[u] == 0:
                queue.append(u)
    done = set(n.as_pointer() for n in order)
    order += [n for n in nodes if n.as_pointer() not in done]  # cycles: compared last
    return order


def find_duplicates(tree, scope=None):
    """Returns [(duplicate_name, keeper_name)] in dependency order."""
    rep = {}      # node pointer -> keeper node
    seen = {}     # signature -> keeper node
    pairs = []
    animated = animated_nodes(tree)
    for n in _topo(tree):
        rep[n.as_pointer()] = n
        if _skip(n) or n.name in animated or (scope is not None and n.name not in scope):
            continue
        ins = []
        for s in n.inputs:
            links = []
            for l in s.links:
                src, muted = _real_source(l)
                keeper = rep.get(src.node.as_pointer(), src.node)
                links.append((keeper.as_pointer(), arrange._sock_index(src, src.node.outputs), muted))
            val = None
            if not links and hasattr(s, "default_value"):
                val = _plain(s.default_value)
            ins.append((s.identifier, s.bl_idname, tuple(links), val))
        # Value, RGB and Normal nodes keep their value on the output socket
        outs = tuple((s.identifier, s.bl_idname,
                      _plain(s.default_value) if hasattr(s, "default_value") else None)
                     for s in n.outputs)
        try:
            sig = repr((n.bl_idname, _settings(n), tuple(ins), outs))
        except Exception:
            continue
        keeper = seen.get(sig)
        if keeper is None:
            seen[sig] = n
        else:
            rep[n.as_pointer()] = keeper
            pairs.append((n.name, keeper.name))
    return pairs


def _relink(tree, dup, keeper):
    """Move dup's output links to keeper. Returns False (and changes nothing)
    if a multi-input socket would end up with keeper twice. Sockets are looked
    up by name and index before each use (Blender 5.x rebuilds reroute sockets
    when links change)."""
    dn, kn = dup.name, keeper.name
    targets = []
    for s in dup.outputs:
        for l in s.links:
            t = (l.to_node.name, arrange._sock_index(l.to_socket, l.to_node.inputs))
            if t not in targets:
                targets.append(t)
    keep_out = set(s.as_pointer() for s in keeper.outputs)
    for tn, ti in targets:
        t = arrange._in(tree, tn, ti)
        if getattr(t, "is_multi_input", False):
            if any(l.from_socket.as_pointer() in keep_out for l in t.links):
                return False
    for tn, ti in targets:
        t = arrange._in(tree, tn, ti)
        old = [(l.from_node.name, arrange._sock_index(l.from_socket, l.from_node.outputs),
                bool(getattr(l, "is_muted", False))) for l in arrange._ordered_links(t)]
        new = [((kn if fn == dn else fn), fi, muted) for fn, fi, muted in old]
        if getattr(t, "is_multi_input", False):
            # rebuild in the original order so Join-style inputs keep their order
            for l in list(t.links):
                tree.links.remove(l)
        for fn, fi, muted in new:
            l = tree.links.new(arrange._out(tree, fn, fi), arrange._in(tree, tn, ti))
            if l is not None and muted and hasattr(l, "is_muted"):
                l.is_muted = True
    return True


def merge_duplicates(tree, selected_only=False):
    """Merge duplicate nodes in one tree. Returns the number of nodes removed."""
    if not supported(tree):
        return 0
    scope = None
    if selected_only:
        scope = set(n.name for n in tree.nodes if n.select)
    removed = 0
    for _ in range(10):  # a skipped multi-input conflict can unblock others
        pairs = find_duplicates(tree, scope)
        changed = 0
        for dup_name, keep_name in pairs:
            dup, keeper = tree.nodes.get(dup_name), tree.nodes.get(keep_name)
            if dup is None or keeper is None:
                continue
            if _relink(tree, dup, keeper):
                tree.nodes.remove(dup)
                changed += 1
        removed += changed
        if not changed:
            break
    if removed and arrange.SNAP in tree.keys():
        del tree[arrange.SNAP]   # the saved layout no longer matches the tree
    return removed
