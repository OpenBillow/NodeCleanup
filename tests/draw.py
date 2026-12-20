"""python3 draw.py result.json out_dir [prefix]: before/after PNGs + overlap/link metrics."""
import sys, os, json
from PIL import Image, ImageDraw

res = json.load(open(sys.argv[1])); out = sys.argv[2]; pre = sys.argv[3] if len(sys.argv) > 3 else ""
os.makedirs(out, exist_ok=True)

def related(a, b, N):
    return a in N[b]["anc"] or b in N[a]["anc"]

def overlaps(N):
    names = list(N); c = 0
    for i, a in enumerate(names):
        ra = N[a]["r"]
        for b in names[i + 1:]:
            if related(a, b, N): continue
            rb = N[b]["r"]
            if ra[0] < rb[0] + rb[2] - 1 and rb[0] < ra[0] + ra[2] - 1 and ra[1] < rb[1] + rb[3] - 1 and rb[1] < ra[1] + ra[3] - 1:
                c += 1
    return c

def bez(l, t):
    x0, y0, x3, y3 = l[:4]; d = max(abs(x3 - x0) * 0.5, 20)
    x1, x2 = x0 + d, x3 - d
    u = 1 - t
    return (u**3*x0 + 3*u*u*t*x1 + 3*u*t*t*x2 + t**3*x3, u**3*y0 + 3*u*u*t*y0 + 3*u*t*t*y3 + t**3*y3)

def behind(D):
    N = D["nodes"]; c = 0
    for l in D["links"]:
        hit = False
        for k in range(2, 39):
            x, y = bez(l, k / 40)
            for nm, n in N.items():
                if n["kind"] == "frame" or nm in (l[4], l[5]): continue
                r = n["r"]
                if r[0] + 2 < x < r[0] + r[2] - 2 and r[1] + 2 < y < r[1] + r[3] - 2:
                    hit = True; break
            if hit: break
        c += hit
    return c

def area(N):
    rs = [n["r"] for n in N.values()]
    x0 = min(r[0] for r in rs); y0 = min(r[1] for r in rs)
    x1 = max(r[0] + r[2] for r in rs); y1 = max(r[1] + r[3] for r in rs)
    return x1 - x0, y1 - y0, (x0, y0)

def draw(D, path, title):
    N = D["nodes"]; w, h, (ox, oy) = area(N)
    pad = 40; s = min(1.0, 1800 / max(w, 1), 1400 / max(h, 1))
    img = Image.new("RGB", (int(w * s) + 2 * pad, int(h * s) + 2 * pad + 20), (40, 40, 40))
    d = ImageDraw.Draw(img)
    P = lambda x, y: (pad + (x - ox) * s, pad + 20 + (y - oy) * s)
    d.text((8, 6), title, fill=(230, 230, 230))
    for nm, n in sorted(N.items(), key=lambda kv: len(kv[1]["anc"])):
        if n["kind"] != "frame": continue
        r = n["r"]; d.rectangle([P(r[0], r[1]), P(r[0] + r[2], r[1] + r[3])], fill=(60, 70, 85), outline=(110, 130, 160))
        d.text(P(r[0] + 6, r[1] + 4), n["label"][:30], fill=(200, 210, 230))
    for nm, n in N.items():
        if n["kind"] == "frame": continue
        r = n["r"]
        if n["kind"] == "reroute":
            d.ellipse([P(r[0] + 4, r[1] + 4), P(r[0] + 12, r[1] + 12)], fill=(200, 200, 200)); continue
        d.rectangle([P(r[0], r[1]), P(r[0] + r[2], r[1] + r[3])], fill=(80, 80, 80), outline=(20, 20, 20))
        d.rectangle([P(r[0], r[1]), P(r[0] + r[2], r[1] + 20)], fill=(110, 75, 60))
        d.text(P(r[0] + 4, r[1] + 4), n["label"][:int(r[2] / 7)], fill=(235, 235, 235))
    for l in D["links"]:
        pts = [P(*bez(l, k / 24)) for k in range(25)]
        d.line(pts, fill=(230, 200, 90), width=2)
    img.save(path)

tot = {"ob": 0, "oa": 0, "bb": 0, "ba": 0}
for name, r in sorted(res.items()):
    B, A_ = r["before"], r["after"]
    ob, oa, bb, ba = overlaps(B["nodes"]), overlaps(A_["nodes"]), behind(B), behind(A_)
    wb, hb, _ = area(B["nodes"]); wa, ha, _ = area(A_["nodes"])
    tot["ob"] += ob; tot["oa"] += oa; tot["bb"] += bb; tot["ba"] += ba
    safe = "".join(c if c.isalnum() else "_" for c in name)
    draw(B, os.path.join(out, f"{pre}{safe}_before.png"), name + " before")
    draw(A_, os.path.join(out, f"{pre}{safe}_after.png"), name + " after")
    print(f"{name[:28]:28} n={len(A_['nodes']):3} overlap {ob:2}->{oa:2} behind {bb:2}->{ba:2} "
          f"size {wb:5.0f}x{hb:5.0f} -> {wa:5.0f}x{ha:5.0f} restore={'ok' if r['restore_ok'] else 'FAIL'} {r['secs']*1000:.0f}ms")
print("TOTAL", tot)
