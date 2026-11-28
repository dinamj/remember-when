"""Step 2: find faces in every photo and match them to the people's join selfies.

OpenCV YuNet (detection) + SFace (recognition), models in backend/services/models/ (gitignored; see README.md here).
"""
import pathlib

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

    def match(self, img_path):
        """Each detected face with its best matching person (or None). A person is assigned at most once per photo."""
        img = cv2.imread(str(img_path))
        h, w = img.shape[:2]
        faces = self.detect(img)
        rows = []
        for f in faces:
            e = self.embed(img, f)
            sims = {pid: float(self.rec.match(e.reshape(1, -1), pe.reshape(1, -1), cv2.FaceRecognizerSF_FR_COSINE))
                    for pid, pe in self.people.items()}
            x, y, fw, fh = (float(v) for v in f[:4])
            rows.append({"box": [round(x / w, 3), round(y / h, 3), round(fw / w, 3), round(fh / h, 3)],
                         "score": round(float(f[14]), 3), "sims": {k: round(v, 3) for k, v in sims.items()}, "person": None})
        # greedy one-to-one assignment by similarity
        pairs = sorted(((s, i, pid) for i, r in enumerate(rows) for pid, s in r["sims"].items() if s >= PROBABLE), reverse=True)
        used_f, used_p = set(), set()
        for s, i, pid in pairs:
            if i not in used_f and pid not in used_p:
                rows[i]["person"], rows[i]["sim"] = pid, round(s, 3)
                rows[i]["match"] = "sure" if s >= SFACE_COSINE else "probable"
                used_f.add(i); used_p.add(pid)
        return rows


def where(box):
    """Plain-words position of a face box for the prompt, e.g. 'left, middle'."""
    cx, cy = box[0] + box[2] / 2, box[1] + box[3] / 2
    col = "left" if cx < 0.36 else "right" if cx > 0.64 else "centre"
    row = "top" if cy < 0.36 else "bottom" if cy > 0.64 else "middle"
    return f"{col}, {row}"
