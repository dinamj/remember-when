"""Uploads are shrunk before they are stored: 1024 px on the long side, JPEG quality 85.

The original is not kept. What the pipeline reads from EXIF (time with its UTC offset, GPS, make and model) is
written back; the EXIF rotation is turned into the pixels, so the stored photo is upright with no Orientation tag.
The colour profile is kept; everything else in the EXIF (maker notes, serial numbers, the embedded thumbnail) is dropped.
"""
import struct

import cv2
import numpy as np

from .photos import exif_of, exif_segment, icc_segments, orientation_of, write_exif

LONG_SIDE = 1024
QUALITY = 85

# EXIF Orientation -> how to turn the stored pixels upright
_UPRIGHT = {
    2: lambda im: cv2.flip(im, 1),
    3: lambda im: cv2.rotate(im, cv2.ROTATE_180),
    4: lambda im: cv2.flip(im, 0),
    5: lambda im: cv2.transpose(im),
    6: lambda im: cv2.rotate(im, cv2.ROTATE_90_CLOCKWISE),
    7: lambda im: cv2.rotate(cv2.transpose(im), cv2.ROTATE_180),
    8: lambda im: cv2.rotate(im, cv2.ROTATE_90_COUNTERCLOCKWISE),
}


def upright(data):
    """data decoded at full size and turned upright by its EXIF Orientation (JPEG only), or None when it can't be read.
    The upload finds faces on this (services/faces.py) and hands it to shrink(), so the photo is decoded once."""
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
    if img is None:
        return None
    turn = orientation_of(data) if data[:2] == b"\xff\xd8" else 1
    return _UPRIGHT[turn](img) if turn in _UPRIGHT else img


def shrink(data, keep_exif=True, img=None):
    """data (a JPEG, or for selfies any image OpenCV reads) as an upright JPEG at most LONG_SIDE px on the long side.
    With keep_exif, the time, GPS, make and model are written back. Never upscales. A JPEG that needs neither turning
    nor shrinking and wouldn't get smaller is returned as it is. None when the image can't be read. img: upright(data),
    when the caller has it already."""
    jpeg = data[:2] == b"\xff\xd8"
    img = upright(data) if img is None else img
    if img is None:
        return None
    turn = orientation_of(data) if jpeg else 1
    h, w = img.shape[:2]
    scale = LONG_SIDE / max(h, w)
    if scale < 1:
        img = cv2.resize(img, (max(1, round(w * scale)), max(1, round(h * scale))), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, QUALITY])
    if not ok:
        return None
    out = buf.tobytes()
    if jpeg:
        seg = b""
        if keep_exif:
            try:
                ex = exif_of(data)
            except (ValueError, KeyError, IndexError, struct.error):   # broken EXIF: stored without, as if it had none
                ex = {"make": None, "model": None, "time": None, "gps": None}
            t = ex["time"]
            off = t.strftime("%z") if t is not None and t.tzinfo else ""
            text = lambda v: v if isinstance(v, str) and v.isascii() else None
            seg = exif_segment(text(ex["make"]), text(ex["model"]), t.strftime("%Y:%m:%d %H:%M:%S") if t else None,
                               f"{off[:3]}:{off[3:5]}" if off else None, ex["gps"])
        out = write_exif(out, seg, icc_segments(data))
        if scale >= 1 and turn == 1 and len(out) >= len(data):
            return data
    return out
