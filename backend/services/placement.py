"""Placement fixes after the venue call: code, no model, the same result
every time. Fixes only clear errors, by the smallest move, and never deletes a prop:

- a prop whose footprint sticks out over the plinth's edge by at least EDGE_MIN m: moved in until it doesn't;
- two solid props on the same level that overlap by at least OVERLAP_MIN m and OVERLAP_SHARE of the smaller one's
  footprint: the smaller one is pushed out of the other (or, if that doesn't work, the other one).

Left alone on purpose (they look intended: don't break scenes that look good for the sake of rules):
seats at tables and counters, anything on another prop ('on'), blankets and rugs, things under a parasol or string
lights, railings, bushes, rocks and reeds, tree canopies (only the trunk counts), laptops. A prop that moves takes
along what stands on it and the people who use it (their 'prop').

Footprints are from the app's scene kit (frontend/src/three/sceneKit.ts, PROPS): metres, at rot 0, [width, depth]
or a radius for round things."""
import math

EDGE_MIN = 0.10      # m a footprint must stick out over the plinth edge to count
OVERLAP_MIN = 0.15   # m two footprints must push into each other to count ...
OVERLAP_SHARE = 0.10 # ... and at least this share of the smaller footprint's area
MARGIN = 0.05        # m of air left after a move

SEATS = {"chair", "campingChair", "barStool", "bench", "sofa", "loungeChair"}
TABLES = {"table", "highTable", "sideTable", "bistroTable", "picnicTable", "counter", "firePit", "kettleGrill"}
# never part of an overlap: flat on the ground, overhead, see-through or soft
NO_OVERLAP = {"blanket", "parasol", "stringLights", "railing", "volleyballNet", "laptop", "bush", "rock", "reeds"}
TREES = {"roundTree", "conifer"}


def _size(p, n, default):
    s = p.get("size")
    if isinstance(s, (int, float)):
        s = [s]
    s = list(s) if isinstance(s, list) else []
    return [s[i] if i < len(s) and isinstance(s[i], (int, float)) else default[i] for i in range(n)]


def _scale(p, default=1.0):
    return _size(p, 1, [default])[0]


def footprint(p):
    """('rect', w, d) or ('circle', r) of a prop at rot 0, or None for a type without one (unknown types)."""
    t = p["type"]
    R = lambda w, d: ("rect", w, d)
    C = lambda r: ("circle", r)
    if t == "block":
        w, _, d = _size(p, 3, [1, 1, 1]); return R(w, d)
    if t == "deck":
        w, _, d = _size(p, 3, [3, 0.4, 2]); return R(w, d)
    if t == "counter":
        w, _, d = _size(p, 3, [2.4, 1.0, 0.6]); return R(w, d)
    if t == "wallShelf":
        w, _, d = _size(p, 3, [2.0, 1.8, 0.35]); return R(w, d)
    if t == "seatBlock":
        px, pz = (p.get("pitch") or [0.58, 0.9])[:2]
        return R(((p.get("cols") or 1) - 1) * px + 0.46, ((p.get("rows") or 1) - 1) * pz + 0.45)
    if t == "table":
        if p.get("shape") == "round":
            return C(_scale(p, 0.3))
        return R(*_size(p, 2, [1.2, 0.6]))
    if t == "sideTable":
        return C(_scale(p, 0.24))
    if t == "highTable":
        return R(*_size(p, 2, [1.2, 0.6]))
    if t == "sofa":
        return R(*_size(p, 2, [2.0, 0.85]))
    if t == "blanket":
        return R(*_size(p, 2, [1.8, 1.4]))
    if t == "planter":
        return R(*_size(p, 2, [1.0, 0.4]))
    if t == "jetty":
        return R(*_size(p, 2, [1.6, 6]))
    if t == "shopWindow":
        return R(_size(p, 1, [4])[0], 0.25)
    if t in ("railing", "volleyballNet", "stringLights"):
        return R(_size(p, 1, [{"railing": 2, "volleyballNet": 9, "stringLights": 4}[t]])[0], 0.08)
    if t == "screen":
        return R(_size(p, 1, [2.2])[0] + 0.06, 0.7)
    if t == "plant":
        return C(0.3 * _scale(p))
    if t in TREES:
        return C(0.18)   # the trunk: canopies may hang over things and the edge, as the kit's tree lines do
    if t == "bush":
        return C(0.45 * _scale(p))
    if t == "rock":
        return C(0.6 * _scale(p, 0.4))
    if t == "ball":
        return C(_scale(p, 0.3) / 2)
    fixed = {"chair": R(0.46, 0.46), "lectern": R(0.62, 0.48), "speakerColumn": R(0.44, 0.5), "loungeChair": R(0.6, 0.55),
             "laptop": R(0.33, 0.23), "signStand": C(0.19), "bistroTable": C(0.74), "barStool": C(0.22),
             "aFrameSign": R(0.54, 0.4), "bin": C(0.21), "kettleGrill": C(0.36), "picnicTable": R(2.0, 1.52),
             "campingChair": R(0.6, 0.5), "cooler": R(0.65, 0.43), "bench": R(1.6, 0.55), "parasol": C(0.24),
             "bicycle": R(0.5, 1.7), "reeds": R(0.9, 0.6), "rowingBoat": R(0.66, 2.66), "streetLamp": C(0.15),
             "firePit": C(0.5), "tent": R(2.2, 2.6), "personStanding": C(0.25)}
    return fixed.get(t)


def polygon(p):
    """The footprint as a convex polygon [(x, z)] in the scene, turned by rot (kit convention: +z is the front)."""
    fp = footprint(p)
    if fp is None:
        return None
    if fp[0] == "circle":
        pts = [(fp[1] * math.cos(i * math.pi / 8), fp[1] * math.sin(i * math.pi / 8)) for i in range(16)]
    else:
        w, d = fp[1] / 2, fp[2] / 2
        pts = [(-w, -d), (w, -d), (w, d), (-w, d)]
    a = math.radians(p.get("rot") or 0)
    c, s = math.cos(a), math.sin(a)
    x0, z0 = p["at"]
    return [(x0 + x * c + z * s, z0 - x * s + z * c) for x, z in pts]   # three.js rotation.y


def _area(poly):
    return abs(sum(poly[i][0] * poly[i - 1][1] - poly[i - 1][0] * poly[i][1] for i in range(len(poly)))) / 2


def _clip(subject, clip):
    """Sutherland-Hodgman: subject polygon cut to the convex clip polygon (both counter-clockwise or both clockwise)."""
    def inside(p, a, b, sign):
        return sign * ((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])) >= 0
    sign = 1 if sum(clip[i - 1][0] * clip[i][1] - clip[i][0] * clip[i - 1][1] for i in range(len(clip))) > 0 else -1
    out = subject
    for i in range(len(clip)):
        a, b = clip[i - 1], clip[i]
        inp, out = out, []
        for j in range(len(inp)):
            p, q = inp[j - 1], inp[j]
            if inside(q, a, b, sign):
                if not inside(p, a, b, sign):
                    out.append(_cross(p, q, a, b))
                out.append(q)
            elif inside(p, a, b, sign):
                out.append(_cross(p, q, a, b))
        if not out:
            return []
    return out


def _cross(p, q, a, b):
    x1, y1, x2, y2, x3, y3, x4, y4 = *p, *q, *a, *b
    den = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if abs(den) < 1e-12:
        return q
    t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / den
    return (x1 + t * (x2 - x1), y1 + t * (y2 - y1))


def push_out(a, b):
    """The shortest move (dx, dz) of polygon a that ends its overlap with polygon b (separating axes), or None when
    they don't overlap."""
    best = None
    for poly in (a, b):
        for i in range(len(poly)):
            ex, ez = poly[i][0] - poly[i - 1][0], poly[i][1] - poly[i - 1][1]
            n = math.hypot(ex, ez)
            if n < 1e-9:
                continue
            ax, az = -ez / n, ex / n
            pa = [x * ax + z * az for x, z in a]
            pb = [x * ax + z * az for x, z in b]
            over = min(max(pa), max(pb)) - max(min(pa), min(pb))
            if over <= 0:
                return None
            # push a towards the side of b it sticks out of least
            d = max(pb) - min(pa) if (min(pa) + max(pa)) / 2 >= (min(pb) + max(pb)) / 2 else -(max(pa) - min(pb))
            if best is None or abs(d) < best[0]:
                best = (abs(d), d * ax, d * az)
    return best[1:] if best else None


def overlap(a, b):
    """(depth in m, share of the smaller footprint's area) of two polygons; (0, 0) when they don't touch."""
    mtv = push_out(a, b)
    if not mtv:
        return 0.0, 0.0
    inter = _clip(a, b)
    return math.hypot(*mtv), (_area(inter) if len(inter) >= 3 else 0.0) / max(1e-9, min(_area(a), _area(b)))


def overhang(poly, plinth):
    """How far the polygon sticks out over the plinth (the kit's rounded rectangle, corner radius as in buildGround),
    as the move (dx, dz) that brings its worst point back onto the edge, or (0, 0)."""
    hx, hz = plinth[0] / 2, plinth[1] / 2
    r = min(1.3, hx / 3, hz / 3)
    worst, mv = 0.0, (0.0, 0.0)
    for x, z in poly:
        cx, cz = max(-hx + r, min(hx - r, x)), max(-hz + r, min(hz - r, z))   # nearest point of the inner rectangle
        dx, dz = x - cx, z - cz
        d = math.hypot(dx, dz) - r
        if d > worst:
            k = d / math.hypot(dx, dz)
            worst, mv = d, (-dx * k, -dz * k)
    return mv


def _level(p):
    return p.get("on") or ""


def _exempt(p, q):
    """Pairs whose overlap is meant: seats at a table or counter, and the types in NO_OVERLAP."""
    if p["type"] in NO_OVERLAP or q["type"] in NO_OVERLAP:
        return True
    ts = {p["type"], q["type"]}
    return bool(ts & SEATS and ts & TABLES)


def fix(props, people, plinth):
    """Moves props (and what stands on them, and the people who use them) in place. props: the layout's props,
    people: its figures, plinth: [width, depth]. Returns the log: one line per move, plus problems left as they were."""
    log = []
    by_id = {p["id"]: p for p in props if p.get("id")}

    def riders(p):   # what moves with p: props on it (and on those), recursively
        out, todo = [], [p.get("id")]
        while todo:
            i = todo.pop()
            for q in props:
                if i and q.get("on") == i and q not in out and q is not p:
                    out.append(q); todo.append(q.get("id"))
        return out

    def move(p, dx, dz):
        for q in [p] + riders(p):
            q["at"] = [round(q["at"][0] + dx, 2), round(q["at"][1] + dz, 2)]
        moved = {q.get("id") for q in [p] + riders(p)}
        for f in people:
            if f.get("prop") in moved:
                f["at"] = [round(f["at"][0] + dx, 2), round(f["at"][1] + dz, 2)]

    def ground(p):   # the prop whose level counts for the plinth: the base of a stack
        while p.get("on") in by_id and by_id[p["on"]] is not p:
            p = by_id[p["on"]]
        return p

    def off(p):
        poly = polygon(p)
        return overhang(poly, plinth) if poly else (0.0, 0.0)

    def clashes(p, ignore=()):
        """The props p clearly overlaps on its level (the pairs in _exempt don't count)."""
        a = polygon(p)
        if a is None:
            return []
        out = []
        for q in props:
            if q is p or q in ignore or _level(q) != _level(p) or _exempt(p, q):
                continue
            b = polygon(q)
            if b is None:
                continue
            depth, share = overlap(a, b)
            if depth >= OVERLAP_MIN and share >= OVERLAP_SHARE:
                out.append((q, depth, share))
        return out

    def name(p):
        return f"{p.get('id') or '?'} ({p['type']})"

    def fits(p):
        """Whether p's footprint can fit on the plinth at all (else moving it in can't help)."""
        poly = polygon(p)
        xs, zs = [x for x, _ in poly], [z for _, z in poly]
        return max(xs) - min(xs) <= plinth[0] - 0.2 and max(zs) - min(zs) <= plinth[1] - 0.2

    # 1. over the edge: props on the ground (a stack moves with its base)
    for p in props:
        if p.get("on") in by_id or polygon(p) is None:
            continue
        off_before = off(p)
        if math.hypot(*off_before) < EDGE_MIN:
            continue
        if not fits(p):
            log.append(f"{name(p)} is bigger than the plinth: left as it is")
            continue
        x0, z0 = p["at"]
        for _ in range(4):   # rounded corners: a few steps
            dx, dz = off(p)
            if math.hypot(dx, dz) < 1e-3:
                break
            n = math.hypot(dx, dz)
            move(p, dx + dx / n * MARGIN, dz + dz / n * MARGIN)
        log.append(f"moved {name(p)} {math.hypot(p['at'][0] - x0, p['at'][1] - z0):.2f} m onto the plinth "
                   f"(it stuck out {math.hypot(*off_before):.2f} m)")

    # 2. clear overlaps on the same level: push the smaller one out, else the bigger one; never off the plinth and
    # never into a third prop. One move at a time, then look again.
    area = lambda p: _area(polygon(p))
    stuck = set()
    for _ in range(100):
        pair = next(((p, q, depth, share) for p in props for q, depth, share in clashes(p)
                     if (id(p), id(q)) not in stuck), None)
        if pair is None:
            break
        p, q, depth, share = pair
        small, big = sorted([p, q], key=area)
        for mover, other in ((small, big), (big, small)):
            mtv = push_out(polygon(mover), polygon(other))
            n = math.hypot(*mtv)
            dx, dz = mtv[0] + mtv[0] / n * MARGIN, mtv[1] + mtv[1] / n * MARGIN
            before = [list(r["at"]) for r in [mover] + riders(mover)], [list(f["at"]) for f in people]
            move(mover, dx, dz)
            if math.hypot(*off(ground(mover))) < EDGE_MIN and not clashes(mover):
                log.append(f"moved {name(mover)} {math.hypot(dx, dz):.2f} m out of {name(other)} "
                           f"(they overlapped {depth:.2f} m, {share:.0%} of the smaller)")
                break
            for r, at in zip([mover] + riders(mover), before[0]):   # undo
                r["at"] = at
            for f, at in zip(people, before[1]):
                f["at"] = at
        else:
            log.append(f"{name(p)} overlaps {name(q)} ({depth:.2f} m): no move fits, left as it is")
            stuck |= {(id(p), id(q)), (id(q), id(p))}
    return list(dict.fromkeys(log))

