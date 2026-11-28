"""Step 1: sort out without AI, never delete. Blur score per photo, bursts of near-duplicates,
and which photos go on to the AI steps (not very blurry, and only the best photo of each burst)."""
import cv2
import numpy as np


def sharpness(img):
    """Variance of the Laplacian on a 1000 px wide grey version. Higher is sharper."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    g = cv2.resize(g, (1000, int(g.shape[0] * 1000 / g.shape[1])), interpolation=cv2.INTER_AREA)
    return float(cv2.Laplacian(g, cv2.CV_64F).var())


def dhash(img, size=8):
    """64-bit difference hash: similar pictures have a small Hamming distance."""
    g = cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (size + 1, size), interpolation=cv2.INTER_AREA)
    return np.packbits((g[:, 1:] > g[:, :-1]).flatten()).tobytes().hex()


def hamming(a, b):
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def sort_out(photos, day_dir, blur_ratio=0.25, burst_seconds=20, burst_hash=22):
    """photos: from photos.load_day, with 'place'. Adds sharpness, dhash, blurry, burst, analyze.

    - blurry: sharpness below blur_ratio x the median sharpness of the same place (light, cameras
      and scenes differ too much for one absolute threshold).
    - burst: same uploader, at most burst_seconds apart, dHash distance at most burst_hash.
    - analyze: not blurry, and the sharpest photo of its burst.
    """
    for p in photos:
        img = cv2.imread(str(day_dir / p["file"]))
        p["sharpness"], p["dhash"] = round(sharpness(img), 1), dhash(img)
    for place in {p["place"] for p in photos}:
        med = float(np.median([p["sharpness"] for p in photos if p["place"] == place]))
        for p in photos:
            if p["place"] == place:
                p["blurry"] = p["sharpness"] < blur_ratio * med
    bursts, n = {}, 0
    by_uploader = {}
    for p in photos:
        by_uploader.setdefault(p["uploader"], []).append(p)
    for lst in by_uploader.values():
        lst.sort(key=lambda p: p["time"])
        for a, b in zip(lst, lst[1:]):
            if (b["time"] - a["time"]).total_seconds() <= burst_seconds and hamming(a["dhash"], b["dhash"]) <= burst_hash:
                if not a.get("burst"):
                    n += 1; a["burst"] = f"burst{n}"
                b["burst"] = a["burst"]
    for p in photos:
        if p.get("burst"):
            bursts.setdefault(p["burst"], []).append(p)
    for members in bursts.values():
        best = max(members, key=lambda p: p["sharpness"])
        for p in members:
            p["burst_best"] = p is best
    for p in photos:
        p["analyze"] = not p["blurry"] and (not p.get("burst") or p["burst_best"])
    return bursts
