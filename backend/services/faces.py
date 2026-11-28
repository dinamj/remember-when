"""Step 2: find faces in every photo and match them to the people's join selfies.

OpenCV YuNet (detection) + SFace (recognition), models in backend/services/models/ (gitignored; see README.md here).

Two ways in: photos uploaded through the app have their faces found and embedded at upload, on
the full-size original (find(), stored in the photos row and handed to the build as faces.json), and the build only
compares those embeddings with the selfies (match_stored()). Photos without stored faces (uploaded before that, the
test days, the CLI) are matched on the stored file as before (match()). Both share the comparison and assignment.
"""
import pathlib
import threading

import cv2
import numpy as np

MODELS = pathlib.Path(__file__).resolve().parent / "models"
SFACE_COSINE = 0.363   # OpenCV's recommended threshold for SFace (cosine similarity): a sure match
PROBABLE = 0.33        # 0.33-0.363: a probable match (tiny faces). On the Berlin test day, wrong people scored at most 0.31


class FaceMatcher:
    def __init__(self, score_threshold=0.7):
        self.det = cv2.FaceDetectorYN.create(str(MODELS / "face_detection_yunet_2023mar.onnx"), "", (320, 320), score_threshold, 0.3, 5000)
        self.rec = cv2.FaceRecognizerSF.create(str(MODELS / "face_recognition_sface_2021dec.onnx"), "")
        self.people = {}   # id -> embedding

    def detect(self, img):
        """Faces as YuNet rows: x, y, w, h, 5 landmarks, score. Large images are scanned at most 1600 px wide."""
        scale = min(1.0, 1600 / max(img.shape[:2]))
        small = cv2.resize(img, None, fx=scale, fy=scale) if scale < 1 else img
        self.det.setInputSize((small.shape[1], small.shape[0]))
        _, faces = self.det.detect(small)
        if faces is None:
            return []
        faces = faces.copy()
        faces[:, :14] /= scale
        return list(faces)

    def embed(self, img, face):
        return self.rec.feature(self.rec.alignCrop(img, face)).flatten()

    def enroll(self, person_id, selfie_path):
        img = cv2.imread(str(selfie_path))
        faces = self.detect(img)
        if not faces:
            raise ValueError(f"no face in selfie {selfie_path}")
        biggest = max(faces, key=lambda f: f[2] * f[3])
        self.people[person_id] = self.embed(img, biggest)

    def find(self, img):
        """The faces in an (upright) image as they are stored at upload: [{box: [x, y, w, h] as 0-1 of the image,
        score, embedding: 128 numbers}]. Boxes are relative, so they fit any copy of the photo (the stored 1024 px one)."""
        h, w = img.shape[:2]
        num = lambda v, n: round(float(v), n) + 0.0   # + 0.0: no -0.0, which Postgres' jsonb would give back as 0.0
        out = []
        for f in self.detect(img):
            out.append({"box": [num(f[0] / w, 4), num(f[1] / h, 4), num(f[2] / w, 4), num(f[3] / h, 4)],
                        "score": num(f[14], 3), "embedding": [num(v, 4) for v in self.embed(img, f)]})
        return out

    def match(self, img_path):
        """Each detected face with its best matching person (or None). A person is assigned at most once per photo."""
        img = cv2.imread(str(img_path))
        h, w = img.shape[:2]
        rows = []
        for f in self.detect(img):
            x, y, fw, fh = (float(v) for v in f[:4])
            rows.append(self._row([x / w, y / h, fw / w, fh / h], float(f[14]), self.embed(img, f)))
        return self._assign(rows)

    def match_stored(self, faces):
        """The same rows as match(), from faces stored at upload (find()) instead of the photo."""
        return self._assign([self._row(f["box"], f["score"], np.asarray(f["embedding"], np.float32)) for f in faces])

    def _row(self, box, score, e):
        sims = {pid: float(self.rec.match(e.reshape(1, -1), pe.reshape(1, -1), cv2.FaceRecognizerSF_FR_COSINE))
                for pid, pe in self.people.items()}
        return {"box": [round(v, 3) for v in box], "score": round(score, 3),
                "sims": {k: round(v, 3) for k, v in sims.items()}, "person": None}

    @staticmethod
    def _assign(rows):
        """Greedy one-to-one assignment by similarity: the closest face and person pair first."""
        pairs = sorted(((s, i, pid) for i, r in enumerate(rows) for pid, s in r["sims"].items() if s >= PROBABLE), reverse=True)
        used_f, used_p = set(), set()
        for s, i, pid in pairs:
            if i not in used_f and pid not in used_p:
                rows[i]["person"], rows[i]["sim"] = pid, round(s, 3)
                rows[i]["match"] = "sure" if s >= SFACE_COSINE else "probable"
                used_f.add(i); used_p.add(pid)
        return rows


_finder, _finder_lock, _no_models = None, threading.Lock(), False


def faces_at_upload(img):
    """find() on an upload's full-size upright image, or None when the face models aren't installed (said once in the
    log; the upload goes on without faces, and the build then matches that photo on its stored copy)."""
    global _finder, _no_models
    with _finder_lock:   # one OpenCV net, not safe to run from two threads at once
        if _finder is None and not _no_models:
            try:
                _finder = FaceMatcher()
            except cv2.error as exc:
                _no_models = True
                print(f"[faces] no face models in {MODELS} ({str(exc).strip()[:120]}): photos are stored without "
                      "faces; the build finds them on the stored copy (backend/services/README.md)", flush=True)
        return None if _finder is None else _finder.find(img)


def where(box):
    """Plain-words position of a face box for the prompt, e.g. 'left, middle'."""
    cx, cy = box[0] + box[2] / 2, box[1] + box[3] / 2
    col = "left" if cx < 0.36 else "right" if cx > 0.64 else "centre"
    row = "top" if cy < 0.36 else "bottom" if cy > 0.64 else "middle"
    return f"{col}, {row}"
