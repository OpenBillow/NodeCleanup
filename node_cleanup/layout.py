"""Layered (Sugiyama-style) graph layout. Pure Python, no bpy.

Coordinates: x grows right, y grows DOWN, positions are box top-left corners.
Links flow left -> right (sources left, outputs right).

Pipeline per connected component:
  1. break cycles (DFS back edges are ignored for layering)
  2. layering: layer 0 = rightmost; layer(n) = 1 + max(layer(consumers))
  3. long edges get dummy nodes in every layer they span (shared per source socket)
  4. crossing reduction: port-aware barycenter sweeps + adjacent transposition
  5. vertical placement: iterative weighted quadratic fit with ordering and
     spacing constraints (pool-adjacent-violators), so links run straight
  6. columns: right-aligned, gap widened where links are steep
Components are stacked vertically (right edges aligned); unlinked boxes are
packed into columns on the left.
"""

import math

# Tuning, found by trial on real trees (Ferris Wheel, grandfather clock).
PORT_SPREAD = 0.98       # crossing count: sockets along a node spread over 98% of its height
TRANSPOSE_PASSES = 8     # adjacent-swap passes per crossing-reduction sweep
SWEEP_ROUNDS = 20        # barycenter sweeps, keeping the best order seen
DUMMY_LINK_WEIGHT = 8.0  # reroute chains count 8x a plain link, so they come out straight
CURVE_WEIGHT = 30.0      # a link drawn as one curve must clear the nodes it passes: strong pull
CURVE_SLOT_CAP = 4.0     # slot height under a steep curve is capped at this many vertical gaps
FIRST_SWEEPS = 40        # placement sweeps on the first round
LATER_SWEEPS = 20        # ...and on each curve-refinement round after it
CURVE_ROUNDS = 6         # direct links: re-fit the curve slots this many times


def _inversions(seq):
    """Number of pairs i<j with seq[i] > seq[j]."""
    n = len(seq)
    if n < 2:
        return 0
    arr = list(seq)
    tmp = [0] * n
    count = 0
    width = 1
    while width < n:
        for lo in range(0, n, 2 * width):
            mid = min(lo + width, n)
            hi = min(lo + 2 * width, n)
            i, j, k = lo, mid, lo
            while i < mid and j < hi:
                if arr[i] <= arr[j]:
                    tmp[k] = arr[i]
                    i += 1
                else:
                    tmp[k] = arr[j]
                    count += mid - i
                    j += 1
                k += 1
            while i < mid:
                tmp[k] = arr[i]
                i += 1
                k += 1
            while j < hi:
                tmp[k] = arr[j]
                j += 1
                k += 1
        arr, tmp = tmp, arr
        width *= 2
    return count


def _isotonic(targets, weights):
    """Weighted least squares fit z (non-decreasing) to targets (PAV)."""
    blocks = []  # [sum_w, sum_wt, count]
    for t, w in zip(targets, weights):
        blocks.append([w, w * t, 1])
        while len(blocks) > 1 and blocks[-2][1] / blocks[-2][0] > blocks[-1][1] / blocks[-1][0]:
            w2, s2, c2 = blocks.pop()
            blocks[-1][0] += w2
            blocks[-1][1] += s2
            blocks[-1][2] += c2
    out = []
    for w, s, c in blocks:
        out.extend([s / w] * c)
    return out


class _Comp:
    pass


def _curve_fraction(x0, x3, xc):
    """Blender draws a link as a bezier with horizontal handles of 0.5*dx, so
    y(x) = y0 + (y3 - y0) * s. Returns s at x = xc."""
    dx = x3 - x0
    if dx <= 1e-6:
        return 0.5
    u = min(1.0, max(0.0, (xc - x0) / dx))
    lo, hi = 0.0, 1.0
    for _ in range(30):
        t = 0.5 * (lo + hi)
        if 1.5 * t - 1.5 * t * t + t * t * t < u:
            lo = t
        else:
            hi = t
    t = 0.5 * (lo + hi)
    return 3 * t * t - 2 * t * t * t


def _break_cycles(members, eks, edges):
    """Depth-first search; returns the set of edge indices that close a cycle
    (they are treated as running backwards)."""
    adj = {i: [] for i in members}
    for k in eks:
        a, _, b, _, _ = edges[k]
        adj[a].append((b, k))
    state = {}
    rev = set()
    has_in = set(edges[k][2] for k in eks)
    for s in sorted(members, key=lambda i: (i in has_in, str(i))):
        if state.get(s):
            continue
        state[s] = 1
        stack = [(s, iter(adj[s]))]
        while stack:
            n, it = stack[-1]
            for b, k in it:
                st = state.get(b, 0)
                if st == 1:
                    rev.add(k)
                elif st == 0:
                    state[b] = 1
                    stack.append((b, iter(adj[b])))
                    break
            else:
                state[n] = 2
                stack.pop()
    return rev


def _assign_layers(members, eks, edges, rev, P):
    """Layer 0 is the outputs (right); every node is one layer left of its
    nearest consumer. Returns (layer, succ)."""
    succ = {i: set() for i in members}
    pred = {i: set() for i in members}
    for k in eks:
        a, _, b, _, _ = edges[k]
        if k in rev:
            a, b = b, a
        succ[a].add(b)
        pred[b].add(a)
    indeg = {i: len(pred[i]) for i in members}
    queue = [i for i in members if indeg[i] == 0]
    topo = []
    while queue:
        n = queue.pop()
        topo.append(n)
        for s in succ[n]:
            indeg[s] -= 1
            if indeg[s] == 0:
                queue.append(s)
    layer = {}
    for n in reversed(topo):
        layer[n] = 1 + max(layer[s] for s in succ[n]) if succ[n] else 0
    # Nodes that never reach an output (dead-end chains) sit next to their
    # producers instead of being pushed to the output column.
    sinks = [n for n in members if not succ[n]]
    outs = [n for n in sinks if n in P["outputs"]] or sinks
    main = set(outs)
    stack = list(outs)
    while stack:
        n = stack.pop()
        for p in pred[n]:
            if p not in main:
                main.add(p)
                stack.append(p)
    for n in topo:
        if (n not in main or n in P["pull_left"]) and pred[n]:
            layer[n] = max(layer[n], min(layer[p] for p in pred[n]) - 1)
    vin = [n for n in members if n in P["virtual"] and not pred[n]]
    if vin:   # a frame's entry point sits at its left edge
        top = max(layer[n] for n in members if n not in vin)
        for n in vin:
            layer[n] = top + 1
    base = min(layer[n] for n in members)
    if base:
        for n in members:
            layer[n] -= base
    return layer, succ


def _long_edge_dummies(eks, edges, rev, layer, boxes, W, H, init, DH, P):
    """Split every edge spanning several layers with one dummy per layer.
    Adds the dummies to layer/W/H/init. Returns (dummies, chains, segs, long_edges)."""
    dummies = {}  # id -> init centre y
    chains = {}
    seg_set = set()
    long_edges = []
    for k in eks:
        if k in rev:
            continue
        a, pa, b, pb, bundle = edges[k]
        la, lb = layer[a], layer[b]
        prev, pprev = a, pa
        chain = []
        ya, yb = boxes[a][3] + pa, boxes[b][3] + pb
        for l in range(la - 1, lb, -1):
            did = ("dummy", bundle if P["reroutes"] else k, l)
            if did not in dummies:
                f = (la - l) / float(la - lb)
                dummies[did] = ya + (yb - ya) * f
                layer[did] = l
                W[did], H[did] = 0.0, DH
                init[did] = dummies[did]
            seg_set.add((prev, pprev, did, DH * 0.5))
            prev, pprev = did, DH * 0.5
            chain.append(did)
        seg_set.add((prev, pprev, b, pb))
        if chain:
            chains[k] = chain
            long_edges.append((a, pa, b, pb, chain))
    segs = list(seg_set)
    return dummies, chains, segs, long_edges


def _canonical_order(layers, layer, segs, members, succ, P):
    """Sort each layer by a start order that does not depend on current positions
    (so running twice gives the same layout): depth-first from the outputs
    through their inputs, top socket first."""
    inc = {n: [] for n in layer}
    for u, pu, v, pv in segs:
        inc[v].append((pv, pu, str(u), u))
    for lst in inc.values():
        lst.sort(key=lambda t: t[:3])
    canon = {}
    starts = sorted([n for n in members if not succ[n]], key=lambda n: (n not in P["outputs"], str(n)))
    starts += sorted(members, key=str)
    for r in starts:
        if r in canon:
            continue
        stack = [r]
        while stack:
            n = stack.pop()
            if n in canon:
                continue
            canon[n] = len(canon)
            for t in reversed(inc[n]):
                if t[3] not in canon:
                    stack.append(t[3])
    for n in layer:
        if n not in canon:
            canon[n] = len(canon)
    for lst in layers:
        lst.sort(key=lambda n: canon[n])


def _reduce_crossings(layers, segs_by_l, H, left_nb, right_nb, maxL):
    """Barycenter sweeps plus transposition, keeping the best order seen.
    Returns (layers, crossings)."""
    pos = {}

    def reindex(l):
        for idx, n in enumerate(layers[l]):
            pos[n] = idx

    for l in range(maxL + 1):
        reindex(l)

    def crossings_between(l):  # between layer l+1 and l
        arr = []
        for u, pu, v, pv in segs_by_l[l]:
            fu = pu / H[u] if H[u] > 0 else 0.5
            fv = pv / H[v] if H[v] > 0 else 0.5
            arr.append((pos[u] + fu * PORT_SPREAD, pos[v] + fv * PORT_SPREAD))
        arr.sort()
        return _inversions([b for _, b in arr])

    def total_crossings():
        return sum(crossings_between(l) for l in range(maxL))

    def reorder(l, nb):
        keyed = []
        for n in layers[l]:
            lst = nb[n]
            if lst:
                bc = sum(pos[m] + f for m, f, _ in lst) / len(lst)
            else:
                bc = pos[n] + 0.5
            keyed.append((bc, pos[n], n))
        keyed.sort(key=lambda t: (t[0], t[1]))
        layers[l] = [t[2] for t in keyed]
        reindex(l)

    def pair_cross(a, b):  # crossings caused by a above b
        c = 0
        for nb in (left_nb, right_nb):
            for m1, f1, o1 in nb[a]:
                k1 = pos[m1] + f1
                for m2, f2, o2 in nb[b]:
                    if k1 > pos[m2] + f2:
                        c += 1
        return c

    def transpose():
        for _ in range(TRANSPOSE_PASSES):
            improved = False
            for l in range(maxL + 1):
                lst = layers[l]
                for i in range(len(lst) - 1):
                    a, b = lst[i], lst[i + 1]
                    if pair_cross(a, b) > pair_cross(b, a):
                        lst[i], lst[i + 1] = b, a
                        pos[a], pos[b] = i + 1, i
                        improved = True
            if not improved:
                break

    best = total_crossings()
    best_layers = [list(x) for x in layers]
    if best > 0:
        for it in range(SWEEP_ROUNDS):
            if it % 2 == 0:
                for l in range(1, maxL + 1):
                    reorder(l, right_nb)
            else:
                for l in range(maxL - 1, -1, -1):
                    reorder(l, left_nb)
            transpose()
            c = total_crossings()
            if c < best:
                best = c
                best_layers = [list(x) for x in layers]
                if c == 0:
                    break
    layers = best_layers
    for l in range(maxL + 1):
        reindex(l)
    return layers, best


def _component(members, eks, boxes, edges, P):
    hgap, vgap = P["hgap"], P["vgap"]
    DH, DGAP = P["dummy_h"], P["dummy_gap"]

    W = {}
    H = {}
    init = {}
    for i in members:
        w, h, ix, iy = boxes[i]
        W[i], H[i] = w, h
        init[i] = iy + h * 0.5

    rev = _break_cycles(members, eks, edges)

    layer, succ = _assign_layers(members, eks, edges, rev, P)

    dummies, chains, segs, long_edges = _long_edge_dummies(eks, edges, rev, layer, boxes, W, H, init, DH, P)

    maxL = max(layer[i] for i in members)
    layers = [[] for _ in range(maxL + 1)]
    for n, l in layer.items():
        layers[l].append(n)
    is_dummy = lambda n: n in dummies

    _canonical_order(layers, layer, segs, members, succ, P)

    # neighbours: left side (layer+1) and right side (layer-1)
    left_nb = {n: [] for n in layer}
    right_nb = {n: [] for n in layer}
    for u, pu, v, pv in segs:
        fu = pu / H[u] if H[u] > 0 else 0.5
        fv = pv / H[v] if H[v] > 0 else 0.5
        right_nb[u].append((v, fv, fu))
        left_nb[v].append((u, fu, fv))
    segs_by_l = [[] for _ in range(maxL + 1)]  # index = layer of right end
    for s in segs:
        segs_by_l[layer[s[2]]].append(s)

    layers, best = _reduce_crossings(layers, segs_by_l, H, left_nb, right_nb, maxL)

    # ---- 5. vertical placement ---------------------------------------------
    # Least squares over linear "terms": sum(c * (y + off)) should be 0.
    # With reroutes, every segment (incl. reroute-to-reroute) is a real link
    # and should be straight. Without, a long edge is ONE curve from a to b;
    # its dummies are free slots that must sit where that curve crosses their
    # column, so the curve never passes behind a node.
    direct = not P["reroutes"]
    virt = P["virtual"]
    curve_dummies = set()
    if direct:
        for a, pa, b, pb, chain in long_edges:
            if a not in virt and b not in virt:
                curve_dummies.update(chain)
    terms = []
    for u, pu, v, pv in segs:
        if u in virt or v in virt:
            continue
        if u in curve_dummies or v in curve_dummies:
            continue
        w = DUMMY_LINK_WEIGHT if (is_dummy(u) or is_dummy(v)) else 1.0
        terms.append([[(u, 1.0, pu), (v, -1.0, pv)], w])
    curve_terms = []
    if direct:
        for a, pa, b, pb, chain in long_edges:
            if a in virt or b in virt:
                continue
            terms.append([[(a, 1.0, pa), (b, -1.0, pb)], 1.0])
            for d in chain:
                t = [[(d, 1.0, DH * 0.5), (a, -0.5, pa), (b, -0.5, pb)], CURVE_WEIGHT]
                terms.append(t)
                curve_terms.append((t, a, b, d))
    node_terms = {n: [] for n in layer}
    for ti, (vars_, w) in enumerate(terms):
        for j, (n, c, off) in enumerate(vars_):
            node_terms[n].append((ti, j))

    def gap(a, b):
        return DGAP if (is_dummy(a) or is_dummy(b)) else vgap

    offsets = []

    def make_offsets():
        del offsets[:]
        for lst in layers:
            off = [0.0]
            for i in range(len(lst) - 1):
                off.append(off[-1] + H[lst[i]] + gap(lst[i], lst[i + 1]))
            offsets.append(off)

    make_offsets()

    y = {}
    for l, lst in enumerate(layers):
        total = offsets[l][-1] + H[lst[-1]]
        for i, n in enumerate(lst):
            y[n] = offsets[l][i] - total * 0.5

    def desired(n):
        sw = 0.0
        st = 0.0
        for ti, j in node_terms[n]:
            vars_, w = terms[ti]
            c_n, off_n = vars_[j][1], vars_[j][2]
            if abs(c_n) < 1e-6:
                continue
            rest = 0.0
            for k2, (m, c, off) in enumerate(vars_):
                if k2 != j:
                    rest += c * (y[m] + off)
            ww = w * c_n * c_n
            sw += ww
            st += ww * (-rest / c_n - off_n)
        return (st / sw, sw) if sw > 0 else (y[n], 0.01)

    def place(l):
        lst = layers[l]
        if curve_dummies:
            # curve slots between the same two nodes take whatever order their
            # curves want: their relative order is not a real crossing
            i = 0
            changed = False
            while i < len(lst):
                if lst[i] in curve_dummies:
                    j = i
                    while j < len(lst) and lst[j] in curve_dummies:
                        j += 1
                    if j - i > 1:
                        run = sorted(lst[i:j], key=lambda n: desired(n)[0] + H[n] * 0.5)
                        if run != lst[i:j]:
                            lst[i:j] = run
                            changed = True
                    i = j
                else:
                    i += 1
            if changed:
                off = [0.0]
                for i in range(len(lst) - 1):
                    off.append(off[-1] + H[lst[i]] + gap(lst[i], lst[i + 1]))
                offsets[l] = off
        tg, wt = [], []
        for i, n in enumerate(lst):
            sw = 0.0
            st = 0.0
            for ti, j in node_terms[n]:
                vars_, w = terms[ti]
                c_n, off_n = vars_[j][1], vars_[j][2]
                if abs(c_n) < 1e-6:
                    continue
                rest = 0.0
                for k2, (m, c, off) in enumerate(vars_):
                    if k2 != j:
                        rest += c * (y[m] + off)
                ww = w * c_n * c_n
                sw += ww
                st += ww * (-rest / c_n - off_n)
            if sw > 0:
                d = st / sw
            else:
                d, sw = y[n], 0.01
            tg.append(d - offsets[l][i])
            wt.append(sw)
        z = _isotonic(tg, wt)
        for i, n in enumerate(lst):
            y[n] = z[i] + offsets[l][i]

    colw = []
    for lst in layers:
        real = [W[n] for n in lst if not is_dummy(n)]
        colw.append(max(real) if real else P["dummy_w"])

    def columns(adaptive):
        right = [0.0] * (maxL + 1)
        for l in range(maxL):
            g = hgap
            if adaptive:
                steep = 0.0
                for u, pu, v, pv in segs_by_l[l]:
                    if u in curve_dummies or v in curve_dummies or u in virt or v in virt:
                        continue
                    steep = max(steep, abs((y[u] + pu) - (y[v] + pv)))
                for a, pa, b, pb, chain in long_edges:
                    if a in virt or b in virt:
                        continue
                    if layer[b] <= l < layer[a]:
                        steep = max(steep, abs((y[a] + pa) - (y[b] + pb)) / (layer[a] - layer[b]))
                g = hgap + min(3.0 * hgap, 0.2 * max(0.0, steep - hgap))
            right[l + 1] = right[l] - colw[l] - g
        return right

    def update_curves(right):
        for t, a, b, d in curve_terms:
            x0 = right[layer[a]]
            x3 = right[layer[b]] - W[b]
            xr = right[layer[d]]
            s0 = _curve_fraction(x0, x3, xr - colw[layer[d]])
            s1 = _curve_fraction(x0, x3, xr)
            s = 0.5 * (s0 + s1)
            # slot tall enough for the curve across the whole column
            span = abs((y[b] + pb) - (y[a] + pa)) * abs(s1 - s0)
            H[d] = DH + min(span, CURVE_SLOT_CAP * vgap)   # cap: a steep curve must not stretch the column
            t[0][0] = (d, 1.0, H[d] * 0.5)
            t[0][1] = (a, -(1.0 - s), t[0][1][2])
            t[0][2] = (b, -s, t[0][2][2])
        make_offsets()

    sweeps = FIRST_SWEEPS
    for rnd in range(CURVE_ROUNDS if direct else 1):
        if direct:
            update_curves(columns(rnd > 0))
        for it in range(sweeps):
            rng = range(maxL + 1) if it % 2 == 0 else range(maxL, -1, -1)
            for l in rng:
                place(l)
        sweeps = LATER_SWEEPS
    right = columns(True)

    res = _Comp()
    res.pos = {}
    res.dpos = {}
    split = set()
    for l, lst in enumerate(layers):
        for n in lst:
            if n in virt:
                continue
            if is_dummy(n):
                cx = right[l] - colw[l] * 0.5
                yc = y[n] + H[n] * 0.5
                if not direct and colw[l] > 3 * P["dummy_w"]:
                    # A link that is not flat must not cross this column's
                    # nodes: put the reroute at the column edge it comes from
                    # or goes to. If both sides slope, use two reroutes (one
                    # per edge) joined by a flat line.
                    din = max([abs(y[m] + fm * H[m] - yc) for m, fm, _ in left_nb[n]] or [0])
                    dout = max([abs(y[m] + fm * H[m] - yc) for m, fm, _ in right_nb[n]] or [0])
                    half = colw[l] * 0.5 - P["dummy_w"] * 0.5
                    if din > 4.0 and dout > 4.0:
                        res.dpos[("L", n)] = (cx - half, yc)
                        res.dpos[("R", n)] = (cx + half, yc)
                        split.add(n)
                        continue
                    cx += half if dout > din else -half
                res.dpos[n] = (cx, yc)
            else:
                res.pos[n] = (right[l] - W[n], y[n])
    # Reroutes mode: a link into an item narrower than its column would travel
    # inside the column (past wider items above/below) before reaching it. A
    # reroute at the column's left edge, level with the socket, makes the last
    # stretch a flat line, which cannot hit anything: items in one column never
    # overlap vertically.
    if split:
        for k, ch in list(chains.items()):
            out = []
            for d in ch:
                out.extend([("L", d), ("R", d)] if d in split else [d])
            chains[k] = out
    if not direct:
        dw = P["dummy_w"]
        into = {}
        for k in eks:
            if k not in rev:
                key = (edges[k][2], round(edges[k][3], 1))
                into[key] = into.get(key, 0) + 1
        for k in eks:
            if k in rev:
                continue
            a, pa, b, pb, bundle = edges[k]
            if b in virt or into[(b, round(pb, 1))] > 1:   # one entry reroute per single link only
                continue
            lb = layer[b]
            if colw[lb] - W[b] < 2.0 * dw:
                continue
            did = ("entry", b, round(pb, 1))
            if did not in res.dpos:
                res.dpos[did] = (right[lb] - colw[lb] + dw * 0.5, y[b] + pb)
                H[did] = DH
            chains[k] = chains.get(k, []) + [did]
        # Links that must run backwards (a cycle between frames): drop below
        # everything they pass, run back along a lane, then rise into the target.
        back = sorted((k for k in eks if k in rev), key=lambda k: (layer[edges[k][0]], str(edges[k][4]), k))
        lane_of = {}
        for k in back:
            a, pa, b, pb, bundle = edges[k]
            la, lb = layer[a], layer[b]
            if lb <= la or a in virt or b in virt:
                continue
            if bundle not in lane_of:
                bottom = max(y[n] + H[n] for l in range(la, lb + 1) for n in layers[l] if n not in virt)
                lane = bottom + vgap + DH * 0.5
                lane = max([lane] + [v + DH + DGAP for v in lane_of.values()])
                lane_of[bundle] = lane
                res.dpos[("back", "R", bundle)] = (right[la] + hgap * 0.5, lane)
            lane = lane_of[bundle]
            did = ("back", "L", k)
            res.dpos[did] = (right[lb] - colw[lb] - hgap * 0.5, lane)
            chains[k] = [("back", "R", bundle), did]
    res.chains = chains
    dw = P["dummy_w"]
    res.rects = [(x, yy, x + W[n], yy + H[n]) for n, (x, yy) in res.pos.items()]
    res.rects += [(x - dw * 0.5, yy - DH * 0.5, x + dw * 0.5, yy + DH * 0.5) for n, (x, yy) in res.dpos.items()]
    xs0 = [x for x, _ in res.pos.values()] + [x - P["dummy_w"] * 0.5 for x, _ in res.dpos.values()]
    xs1 = [res.pos[n][0] + W[n] for n in res.pos] + [x + P["dummy_w"] * 0.5 for x, _ in res.dpos.values()]
    ys0 = [yy for _, yy in res.pos.values()] + [yy - DH * 0.5 for _, yy in res.dpos.values()]
    ys1 = [res.pos[n][1] + H[n] for n in res.pos] + [yy + DH * 0.5 for _, yy in res.dpos.values()]
    res.bbox = (min(xs0), min(ys0), max(xs1), max(ys1))
    res.key = min(str(n) for n in members)
    res.crossings = best
    return res


def layout(boxes, edges, hgap=60.0, vgap=30.0, dummy_h=12.0, dummy_gap=10.0, dummy_w=16.0, outputs=(),
           reroutes=False, virtual=(), pull_left=()):
    """Lay out boxes.

    boxes: {id: (w, h, init_x, init_y)}  init = original top-left (y down), used
           only for tie-breaking and keeping the user's rough ordering.
    edges: [(src_id, src_port_y, dst_id, dst_port_y, bundle_key)]; port_y is
           measured from the box top. Edges sharing bundle_key share dummies.
    Returns (pos, chains, dummies, size, crossings):
      pos     {id: (x, y)} top-left, bounding box starts at (0, 0)
      chains  {edge_index: [dummy_id, ...]} ordered source -> target
      dummies {dummy_id: (cx, cy)} centres
      size    (w, h) of the whole layout
    reroutes: True if dummies become reroute nodes (links bend at them);
              False: each long edge stays one curve and dummies only reserve
              the free slot that curve passes through.
    virtual: ids of invisible boundary points (a frame's entry/exit). They
             steer layering and order but get no position and no space.
    pull_left: ids placed next to their sources instead of their consumers
               (a Combine Bundle, so the bundle link is the long one).
    outputs: ids of real outputs; chains that never reach one are kept next
             to their producers. If a component has none, every sink counts.
    """
    P = dict(hgap=hgap, vgap=vgap, dummy_h=dummy_h, dummy_gap=dummy_gap, dummy_w=dummy_w,
             outputs=set(outputs), reroutes=reroutes, virtual=set(virtual),
             pull_left=set(pull_left))
    ids = list(boxes)
    if not ids:
        return {}, {}, {}, (0.0, 0.0), 0
    parent = {i: i for i in ids}

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    good = []
    for k, e in enumerate(edges):
        a, b = e[0], e[2]
        if a == b or a not in boxes or b not in boxes:
            continue
        good.append(k)
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
    linked = set()
    for k in good:
        linked.add(edges[k][0])
        linked.add(edges[k][2])
    comps = {}
    for i in ids:
        if i in linked:
            comps.setdefault(find(i), []).append(i)
    comp_edges = {}
    for k in good:
        comp_edges.setdefault(find(edges[k][0]), []).append(k)

    results = [_component(m, comp_edges[r], boxes, edges, P) for r, m in comps.items()]
    results.sort(key=lambda c: (-len(c.pos), c.key))

    # unlinked boxes: a roughly square grid, packed like a component
    iso = [i for i in ids if i not in linked and i not in P["virtual"]]
    if iso:
        iso.sort(key=str)
        area = sum(boxes[i][0] * boxes[i][1] for i in iso)
        limit = max(max(boxes[i][1] for i in iso), math.sqrt(area) * 1.3)
        g = _Comp()
        g.pos, g.dpos, g.chains, g.crossings, g.rects = {}, {}, {}, 0, []
        x = yy = 0.0
        cw = 0.0
        for i in iso:
            w, h = boxes[i][0], boxes[i][1]
            if yy > 0 and yy + h > limit:
                x -= cw + hgap
                yy, cw = 0.0, 0.0
            g.pos[i] = (x, yy)
            cw = max(cw, w)
            yy += h + vgap
        # right-align each column
        for i, (px, py) in list(g.pos.items()):
            g.rects.append((px, py, px + boxes[i][0], py + boxes[i][1]))
        g.bbox = (min(r[0] for r in g.rects), min(r[1] for r in g.rects),
                  max(r[2] for r in g.rects), max(r[3] for r in g.rects))
        results.append(g)

    # pack components: biggest first, the rest into free space around it
    # (not right of the main graph's outputs when avoidable)
    clear = max(hgap, vgap)
    placed = []
    total = None
    main_x1 = 0.0
    pos, dpos, chains = {}, {}, {}
    crossings = 0
    for bi, c in enumerate(results):
        bx0, by0, bx1, by1 = c.bbox
        w, h = bx1 - bx0, by1 - by0
        if total is None:
            cx, cy = 0.0, 0.0
            main_x1 = w
        else:
            cands = set()
            for x0, y0, x1, y1 in placed + [total]:
                cands.update([(x1 + clear, y0), (x1 + clear, y1 - h), (x0, y1 + clear), (x1 - w, y1 + clear),
                              (x0 - clear - w, y0), (x0 - clear - w, y1 - h), (x0, y0 - clear - h),
                              (x1 - w, y0 - clear - h)])
            best = None
            for cx, cy in cands:
                hit = False
                for r in placed:
                    if cx < r[2] + clear and r[0] - clear < cx + w and cy < r[3] + clear and r[1] - clear < cy + h:
                        hit = True
                        break
                if hit:
                    continue
                ux0, uy0 = min(total[0], cx), min(total[1], cy)
                ux1, uy1 = max(total[2], cx + w), max(total[3], cy + h)
                score = (ux1 - ux0) * (uy1 - uy0)
                if cx + w > main_x1 + 1.0:
                    score *= 1.5
                key = (score, cy, -cx)
                if best is None or key < best[0]:
                    best = (key, cx, cy)
            cx, cy = best[1], best[2]
        dx, dy = cx - bx0, cy - by0
        for n, (x, yy) in c.pos.items():
            pos[n] = (x + dx, yy + dy)
        for n, (x, yy) in c.dpos.items():
            dpos[n] = (x + dx, yy + dy)
        for r in c.rects:
            placed.append((r[0] + dx, r[1] + dy, r[2] + dx, r[3] + dy))
        nb = (cx, cy, cx + w, cy + h)
        total = nb if total is None else (min(total[0], nb[0]), min(total[1], nb[1]),
                                         max(total[2], nb[2]), max(total[3], nb[3]))
        chains.update(c.chains)
        crossings += c.crossings

    # normalise to (0, 0)
    ox, oy = total[0], total[1]
    pos = {n: (x - ox, yy - oy) for n, (x, yy) in pos.items()}
    dpos = {n: (x - ox, yy - oy) for n, (x, yy) in dpos.items()}
    return pos, chains, dpos, (total[2] - ox, total[3] - oy), crossings
