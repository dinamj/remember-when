"""Where the photo markers (photo poles) stand in a scene. They start where the photo was taken (camera_at) and are
then nudged so they never stand on or right next to the group's figures, and don't crowd each other.

The scene should be nice to look at, not an exact reconstruction, so a marker may move 1-2 m from the
real spot to keep a clear view of the people.
"""
import math

CLEAR = 1.8      # metres between a marker and any figure
APART = 1.4      # metres between two markers
MAX_SHIFT = 3.0  # never move a marker further than this from where the photo was taken
MARGIN = 0.5     # keep markers this far inside the plinth
# The scenes open with the camera south-east of the plinth and above it (x east, z south). A marker's frame floats
# above the ground, so one standing between that camera and a figure hides the figure: keep markers out of a corridor
# from each figure towards the camera.
VIEW = (0.5, 0.87)   # unit vector from the scene towards the default camera, on the ground
CORRIDOR = 4.5       # how far towards the camera the corridor reaches
HALF_WIDTH = 1.3     # half its width


def nudge(points, figures, plinth, iterations=40):
    """points: [[x, z]] marker positions; figures: [[x, z]] people; plinth: [width, depth]. Returns new positions."""
    hx, hz = plinth[0] / 2 - MARGIN, plinth[1] / 2 - MARGIN
    start = [list(p) for p in points]
    pts = [list(p) for p in points]
    gx = sum(f[0] for f in figures) / len(figures) if figures else 0.0
    gz = sum(f[1] for f in figures) / len(figures) if figures else 0.0
    for _ in range(iterations):
        moved = False
        for i, p in enumerate(pts):
            dx = dz = 0.0
            for f in figures:
                d = math.dist(p, f)
                if d < CLEAR:
                    # away from the figure; if exactly on it, away from the group's centre (or south, towards the viewer)
                    ux, uz = (p[0] - f[0], p[1] - f[1]) if d > 1e-3 else (p[0] - gx, p[1] - gz)
                    n = math.hypot(ux, uz) or 1.0
                    if n < 1e-3:
                        ux, uz, n = 0.0, 1.0, 1.0
                    dx += ux / n * (CLEAR - d); dz += uz / n * (CLEAR - d)
                # in front of the figure as seen from the default camera: push sideways, out of the corridor
                rx, rz = p[0] - f[0], p[1] - f[1]
                along, side = rx * VIEW[0] + rz * VIEW[1], rx * -VIEW[1] + rz * VIEW[0]
                if 0 < along < CORRIDOR and abs(side) < HALF_WIDTH:
                    sgn = 1.0 if side >= 0 else -1.0
                    push = HALF_WIDTH - abs(side)
                    dx += -VIEW[1] * sgn * push; dz += VIEW[0] * sgn * push
            for j, q in enumerate(pts):
                if j != i:
                    d = math.dist(p, q)
                    if d < APART:
                        ux, uz = (p[0] - q[0], p[1] - q[1]) if d > 1e-3 else (1.0, 0.0)
                        n = math.hypot(ux, uz) or 1.0
                        dx += ux / n * (APART - d) / 2; dz += uz / n * (APART - d) / 2
            if dx or dz:
                moved = True
                p[0] = min(hx, max(-hx, p[0] + dx * 0.6))
                p[1] = min(hz, max(-hz, p[1] + dz * 0.6))
                sx, sz = p[0] - start[i][0], p[1] - start[i][1]
                s = math.hypot(sx, sz)
                if s > MAX_SHIFT:
                    p[0] = start[i][0] + sx / s * MAX_SHIFT; p[1] = start[i][1] + sz / s * MAX_SHIFT
        if not moved:
            break
    return [[round(p[0], 2), round(p[1], 2)] for p in pts]
