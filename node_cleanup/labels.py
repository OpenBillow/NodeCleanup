"""Name the source and target on this add-on's reroutes along long links.

Blender draws a reroute's label just below it, and shows an unlabelled reroute
with the label of the nearest labelled reroute before it. So each label is set
once and the reroutes after it are blanked.
"""

import re

from .arrange import AUTO, REROUTE, abs_loc, is_reroute

MAX_CHAIN = 10000   # reroutes can be wired into a loop; never walk one for ever


class _Links:
    """Links by socket, indexed once: socket.links scans every link of the tree
    on each call. Labelling never changes links, so the index stays valid."""

    def __init__(self, tree):
        self.by = {}
        for l in tree.links:
            self.by.setdefault(l.to_socket.as_pointer(), []).append(l)
            self.by.setdefault(l.from_socket.as_pointer(), []).append(l)

    def of(self, sock):
        return self.by.get(sock.as_pointer(), [])

    def source(self, node):
        """The node feeding a reroute's input."""
        return self.of(node.inputs[0])[0].from_node


def _link_source(r, ix=None):
    """Real (node, socket) feeding reroute r."""
    ix = ix or _Links(r.id_data)
    for _ in range(MAX_CHAIN):
        if not (is_reroute(r) and r.inputs[0].is_linked):
            break
        l = ix.of(r.inputs[0])[0]
        r, sock = l.from_node, l.from_socket
        if not is_reroute(r):
            return r, sock
    return None, None


def _real_targets(r, ix, seen=None):
    seen = set() if seen is None else seen
    out = []
    for l in ix.of(r.outputs[0]):
        t = l.to_node
        if t.name in seen:
            continue
        seen.add(t.name)
        out += _real_targets(t, ix, seen) if is_reroute(t) else [t]
    return out


def _node_title(n):
    t = n.label or re.sub(r"\.\d{3}$", "", n.name)
    return "%s : %s" % (n.parent.label or n.parent.name, t) if n.parent is not None else t


def _fit_label(src, more, dst, tail, cap=63):
    """'src more to dst tail' in at most cap characters (Blender's label limit)."""
    for m in (more, ""):
        full = "%s%s to %s%s" % (src, m, dst, tail)
        if len(full.encode()) <= cap:
            return full
    room = cap - len(" to ") - len(tail)
    half = room // 2
    cut = lambda x, n: x if len(x) <= n else x[:max(1, n - 3)] + "..."
    if len(src) <= half:
        return "%s to %s%s" % (src, cut(dst, room - len(src)), tail)
    if len(dst) <= half:
        return "%s to %s%s" % (cut(src, room - len(dst)), dst, tail)
    out = "%s to %s%s" % (cut(src, half), cut(dst, room - half), tail)
    while len(out.encode()) > cap:   # non-ASCII names
        out = out[:-4] + "..."
    return out


LABEL_CHAR = 6.5   # average label character width in node space
LABEL_H = 20.0     # label line height


def label_long_links(tree, min_len=1200.0, spacing=40.0):
    """Name source and target on this add-on's reroutes at the start, middle
    and end of a long link. Ends before middles, longest links first; a label is shown only if its box keeps `spacing`
    clear of every label already placed."""
    cands = []
    ix = _Links(tree)
    for r in tree.nodes:
        if not (is_reroute(r) and r.get(AUTO)) or not r.inputs[0].is_linked:
            continue
        first = not is_reroute(ix.source(r))
        direct = [l.to_node for l in ix.of(r.outputs[0]) if not is_reroute(l.to_node)]
        if not first and not direct:
            continue
        src, sock = _link_source(r, ix)
        if src is None:
            continue
        ends = _real_targets(r, ix) if first else direct
        sx = abs_loc(src)[0]
        d = max(abs(abs_loc(t)[0] - sx) for t in ends) if ends else 0.0
        if d < min_len:
            continue
        name = _node_title(src)
        more = ""
        if sum(1 for o in src.outputs if getattr(o, "enabled", True) and o.is_linked) > 1:
            more = " > " + sock.name
        dst = []
        for t in sorted(ends, key=lambda t: -abs_loc(t)[1]):   # top first
            tt = _node_title(t)
            if tt not in dst:
                dst.append(tt)
        tail = " +%d" % (len(dst) - 1) if len(dst) > 1 else ""
        text = _fit_label(name, more, dst[0], tail)
        cands.append((0, -d, r.name, text))
        if direct and not first:
            # middle: the reroute on the way here closest to halfway across
            path, u = [], ix.source(r)
            while (len(path) < MAX_CHAIN and is_reroute(u) and u.inputs[0].is_linked
                   and is_reroute(ix.source(u))):
                path.append(u)
                u = ix.source(u)
            if path:
                mx = 0.5 * (sx + sum(abs_loc(t)[0] for t in direct) / len(direct))
                m = min(path, key=lambda u: (abs(abs_loc(u)[0] - mx), u.name))
                cands.append((1, -d, m.name, text))
    placed, done = [], set()
    for _, _, rn, text in sorted(cands):   # ends before middles, longest first
        if rn in done:
            continue
        done.add(rn)
        x, y = abs_loc(tree.nodes[rn])
        w = len(text) * LABEL_CHAR
        # Blender draws it centred just below the reroute (y grows up here)
        lab = (x - w * 0.5, y - REROUTE * 0.5 - LABEL_H, x + w * 0.5, y - REROUTE * 0.5)
        box = (lab[0] - spacing, lab[1] - spacing, lab[2] + spacing, lab[3] + spacing)
        if any(box[0] < b[2] and b[0] < box[2] and box[1] < b[3] and b[1] < box[3] for b in placed):
            continue
        placed.append(lab)
        tree.nodes[rn].label = text
    # Newer Blender shows an unlabelled reroute with the label of the nearest
    # labelled reroute upstream, which would repeat ours along the whole link.
    # A blank label stops that.
    for r in tree.nodes:
        if not (is_reroute(r) and r.get(AUTO)) or r.label:
            continue
        u = r
        for _ in range(MAX_CHAIN):
            if not (is_reroute(u) and u.inputs[0].is_linked):
                break
            u = ix.source(u)
            if is_reroute(u) and u.label:
                if u.get(AUTO) and u.label.strip():
                    r.label = " "
                break
    return len(placed)
