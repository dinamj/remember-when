"""Downloads the two OpenCV face models into backend/services/models/ (gitignored) and checks them against the files
the team uses. The Docker image runs it (Dockerfile); also works instead of the curl line in backend/services/README.md:

    .venv/bin/python backend/tools/get_face_models.py
"""
import hashlib
import pathlib
import urllib.request

BASE = "https://github.com/opencv/opencv_zoo/raw/main/models/"
MODELS = {
    "face_detection_yunet/face_detection_yunet_2023mar.onnx": "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    "face_recognition_sface/face_recognition_sface_2021dec.onnx": "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
}
OUT = pathlib.Path(__file__).resolve().parents[1] / "services" / "models"

if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for path, sha in MODELS.items():
        data = urllib.request.urlopen(BASE + path, timeout=120).read()
        if hashlib.sha256(data).hexdigest() != sha:
            raise SystemExit(f"{path}: not the expected file (SHA-256 differs)")
        (OUT / path.rsplit("/", 1)[1]).write_bytes(data)
        print("ok", path.rsplit("/", 1)[1])
