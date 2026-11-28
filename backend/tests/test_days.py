import json
from pathlib import Path

import pytest

import store

REPO = Path(__file__).resolve().parents[2]
BERLIN = REPO / "testdata" / "berlin-day"
BEN_PHOTO = BERLIN / "photos" / "ben" / "20260718_092031.jpg"


def make_day(client, name="Big Saturday", date="2026-07-18"):
    r = client.post("/api/days", json={"name": name, "date": date})
    assert r.status_code == 201, r.text
    return r.json()


def add_person(client, day_id, name="Mia", color="fuchsia", **extra):
    files = extra.pop("files", None)
    data = {"name": name, "color": color, "pronouns": extra.pop("pronouns", "she/her"), "consent": "true", **extra}
    return client.post(f"/api/days/{day_id}/people", data=data, files=files)




def test_create_and_get_day(client):
    day = make_day(client)
    assert day["id"].startswith("big-saturday-") and len(day["id"]) == len("big-saturday-") + 4
    assert day["genre"] == "nature" and day["host_person"] is None and day["people"] == []
    folder = store.day_dir(day["id"])
    assert (folder / "photos").is_dir() and (folder / "selfies").is_dir()
    assert json.loads((folder / "people.json").read_text()) == {}
    got = client.get(f"/api/days/{day['id']}").json()
    assert got == day
    assert client.get("/api/days/nope-0000").status_code == 404






def test_add_person_and_people_json(client):
    day = make_day(client)
    r = add_person(client, day["id"], host="true")
    assert r.status_code == 201, r.text
    assert r.json() == {"id": "mia", "name": "Mia", "pronouns": "she/her", "color": "fuchsia", "has_selfie": False, "selfie_url": None,
                        "consent": True, "photo_count": 0}
    r = add_person(client, day["id"], name="Mia", color="cobalt", pronouns="", host="true")
    assert r.json()["id"] == "mia-2" and r.json()["pronouns"] is None
    got = client.get(f"/api/days/{day['id']}").json()
    assert got["host_person"] == "mia"   # the first host stays
    assert [p["id"] for p in got["people"]] == ["mia", "mia-2"]
    people = json.loads((store.day_dir(day["id"]) / "people.json").read_text())
    assert people == {"mia": {"name": "Mia", "pronouns": "she/her", "color": "fuchsia"}, "mia-2": {"name": "Mia", "color": "cobalt"}}


def test_taken_and_unknown_colour(client):
    day = make_day(client)
    add_person(client, day["id"])
    r = add_person(client, day["id"], name="Ben", color="fuchsia")
    assert r.status_code == 409 and "Mia" in r.json()["detail"]
    assert add_person(client, day["id"], name="Ben", color="violet").status_code == 422
    assert add_person(client, day["id"], name=" ", color="cobalt").status_code == 422


def test_selfie(client):
    day = make_day(client)
    jpeg = (BERLIN / "selfies" / "mia.jpg").read_bytes()
    r = add_person(client, day["id"], files={"selfie": ("me.jpg", jpeg, "image/jpeg")})
    assert r.json()["has_selfie"] is True
    assert (store.day_dir(day["id"]) / "selfies" / "mia.jpg").read_bytes()[:2] == b"\xff\xd8"
    # without consent, the selfie isn't kept
    r = add_person(client, day["id"], name="Ben", color="tangerine", consent="false", files={"selfie": ("me.jpg", jpeg, "image/jpeg")})
    assert r.json()["has_selfie"] is False and r.json()["consent"] is False
    assert not (store.day_dir(day["id"]) / "selfies" / "ben.jpg").exists()
    # a PNG is converted to JPEG
    cv2 = pytest.importorskip("cv2")
    import numpy as np

    ok, png = cv2.imencode(".png", np.full((20, 20, 3), 200, np.uint8))
    r = add_person(client, day["id"], name="Lea", color="emerald", files={"selfie": ("me.png", png.tobytes(), "image/png")})
    assert r.json()["has_selfie"] is True
    assert (store.day_dir(day["id"]) / "selfies" / "lea.jpg").read_bytes()[:2] == b"\xff\xd8"
    # not an image: refused, nobody added
    r = add_person(client, day["id"], name="Jonas", color="cobalt", files={"selfie": ("x.txt", b"hello", "text/plain")})
    assert r.status_code == 415
    assert "jonas" not in [p["id"] for p in client.get(f"/api/days/{day['id']}").json()["people"]]


def test_upload_photos(client):
    day = make_day(client)
    add_person(client, day["id"], name="Ben", color="tangerine")
    jpeg = BEN_PHOTO.read_bytes()
    r = client.post(f"/api/days/{day['id']}/people/ben/photos", files=[
        ("files", (BEN_PHOTO.name, jpeg, "image/jpeg")),
        ("files", ("notes.txt", b"not a photo", "text/plain")),
    ])
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["skipped"] == [{"file": "notes.txt", "reason": "only JPEG photos for now"}]
    [p] = body["added"]
    assert p["id"] == f"ben/{BEN_PHOTO.name}" and p["file"] == f"photos/ben/{BEN_PHOTO.name}"
    assert p["taken_at"] == "2026-07-18T09:20:31+02:00"
    assert p["lat"] == pytest.approx(52.47794, abs=1e-4) and p["lng"] == pytest.approx(13.42613, abs=1e-4)
    assert p["has_time"] and p["has_place"]

    # same name, another photo: kept as -2; the same photo again: skipped
    other = next(f for f in sorted(BEN_PHOTO.parent.glob("*.jpg")) if f != BEN_PHOTO).read_bytes()
    r = client.post(f"/api/days/{day['id']}/people/ben/photos", files=[
        ("files", (BEN_PHOTO.name, other, "image/jpeg")),
        ("files", (BEN_PHOTO.name, jpeg, "image/jpeg")),
    ]).json()
    assert [a["id"] for a in r["added"]] == ["ben/20260718_092031-2.jpg"]
    assert r["skipped"][0]["reason"] == "already added"

    photos = client.get(f"/api/days/{day['id']}/photos?person=ben").json()
    assert len(photos) == 2
    assert client.get(f"/api/days/{day['id']}").json()["people"][0]["photo_count"] == 2
    assert client.post(f"/api/days/{day['id']}/people/nobody/photos", files=[("files", ("a.jpg", jpeg, "image/jpeg"))]).status_code == 404


def test_file_route(client):
    day = make_day(client)
    add_person(client, day["id"], name="Ben", color="tangerine")
    jpeg = BEN_PHOTO.read_bytes()
    p = client.post(f"/api/days/{day['id']}/people/ben/photos", files=[("files", ("a.jpg", jpeg, "image/jpeg"))]).json()["added"][0]
    r = client.get(p["url"])
    assert r.status_code == 200 and r.content == (store.day_dir(day["id"]) / p["file"]).read_bytes()
    assert client.get(f"/api/days/{day['id']}/files/photos/ben/missing.jpg").status_code == 404
    # ../ (encoded, so the client doesn't collapse it) must not leave the day folder
    r = client.get(f"/api/days/{day['id']}/files/%2e%2e%2f%2e%2e%2fapp.db")
    assert r.status_code == 403 and r.content != store.db_path().read_bytes()
    r = client.get(f"/api/days/{day['id']}/files/..%2F..%2Fapp.db")
    assert r.status_code == 403


def test_file_route_thumbnail(client):
    import cv2
    import numpy as np

    day = make_day(client)
    add_person(client, day["id"], name="Ben", color="tangerine")
    # a portrait photo, 750 x 1000, bigger than the thumbnail
    ok, buf = cv2.imencode(".jpg", np.full((1000, 750, 3), 128, np.uint8))
    p = client.post(f"/api/days/{day['id']}/people/ben/photos", files=[("files", ("tall.jpg", buf.tobytes(), "image/jpeg"))]).json()["added"][0]
    r = client.get(p["url"] + "?w=300")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    img = cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_COLOR)
    assert img.shape[:2] == (400, 300)
    cached = store.day_dir(day["id"]) / "out" / "thumbs" / "300" / p["file"]
    assert cached.is_file() and cached.read_bytes() == r.content
    # narrower than asked: the photo as it is
    assert client.get(p["url"] + "?w=2000").content == (store.day_dir(day["id"]) / p["file"]).read_bytes()
    assert client.get(p["url"] + "?w=5").status_code == 422
    # the same path checks as without w
    assert client.get(f"/api/days/{day['id']}/files/%2e%2e%2f%2e%2e%2fapp.db?w=300").status_code == 403
    assert client.get(f"/api/days/{day['id']}/files/photos/ben/missing.jpg?w=300").status_code == 404
    (store.day_dir(day["id"]) / "notes.txt").write_text("hi")
    assert client.get(f"/api/days/{day['id']}/files/notes.txt?w=300").status_code == 415


def test_photos_sorted_no_time_last(client):
    day = make_day(client)
    add_person(client, day["id"], name="Ben", color="tangerine")
    # a JPEG without EXIF: no time, no place
    cv2 = pytest.importorskip("cv2")
    import numpy as np

    ok, bare = cv2.imencode(".jpg", np.full((8, 8, 3), 100, np.uint8))
    client.post(f"/api/days/{day['id']}/people/ben/photos", files=[
        ("files", ("bare.jpg", bare.tobytes(), "image/jpeg")),
        ("files", ("a.jpg", BEN_PHOTO.read_bytes(), "image/jpeg")),
    ])
    photos = client.get(f"/api/days/{day['id']}/photos").json()
    assert [p["file"].rsplit("/", 1)[1] for p in photos] == ["a.jpg", "bare.jpg"]
    assert photos[1]["has_time"] is False and photos[1]["has_place"] is False


def test_upload_shrinks_upright_and_keeps_time_and_place(client):
    """A phone photo held upright is stored sideways plus an EXIF Orientation. The stored copy must be at most 1024 px,
    upright in its pixels (no Orientation left to apply twice) and keep the time and GPS the pipeline reads."""
    import datetime as dt

    import cv2
    import numpy as np

    from services.photos import exif_segment, read_exif, write_exif

    day = make_day(client)
    add_person(client, day["id"], name="Ben", color="tangerine")
    sideways = np.full((1500, 2000, 3), 90, np.uint8)
    sideways[:300, :300] = (0, 0, 255)   # red in the stored top-left: the top-right once turned 90° clockwise (6)
    ok, buf = cv2.imencode(".jpg", sideways, [cv2.IMWRITE_JPEG_QUALITY, 95])
    upload = write_exif(buf.tobytes(), exif_segment("Apple", "iPhone 15", "2026:07:04 14:03:12", "-04:00",
                                                    (40.712345, -74.006789), orientation=6))
    p = client.post(f"/api/days/{day['id']}/people/ben/photos", files=[("files", ("IMG_0001.jpg", upload, "image/jpeg"))]).json()["added"][0]
    stored = store.day_dir(day["id"]) / p["file"]

    raw = cv2.imread(str(stored), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
    assert raw.shape[:2] == (1024, 768)
    assert raw[50, 768 - 50, 2] > 200 and raw[50, 50, 2] < 150   # turned clockwise, not mirrored or the other way
    assert cv2.imread(str(stored)).shape[:2] == (1024, 768)     # as a browser shows it: no Orientation left over
    ex = read_exif(stored)
    assert ex["time"] == dt.datetime(2026, 7, 4, 14, 3, 12, tzinfo=dt.timezone(dt.timedelta(hours=-4)))
    assert ex["gps"] == pytest.approx((40.712345, -74.006789), abs=1e-6)
    assert (ex["make"], ex["model"]) == ("Apple", "iPhone 15")
    assert p["taken_at"] == "2026-07-04T14:03:12-04:00"


def test_delete_day_removes_only_that_day(client):
    """Local backend: Delete day removes the day's rows and its folder, and nothing of another day."""
    day, other = make_day(client), make_day(client, "Other day")
    add_person(client, day["id"], host="true")
    client.post(f"/api/days/{day['id']}/people/mia/photos", files=[("files", ("a.jpg", BEN_PHOTO.read_bytes(), "image/jpeg"))])
    r = client.delete(f"/api/days/{day['id']}")
    assert r.status_code == 200 and r.json() == {"id": day["id"], "files_deleted": True}
    assert not store.day_dir(day["id"]).exists() and store.day_dir(other["id"]).is_dir()
    assert client.get(f"/api/days/{day['id']}").status_code == 404
    assert [d["id"] for d in client.get("/api/days").json()] == [other["id"]]
    with store.SqliteRepo() as r:
        assert r.people(day["id"]) == [] and r.photos(day["id"]) == []
    assert client.delete(f"/api/days/{day['id']}").status_code == 404


def test_remove_person_and_their_photos_leave_the_episode(client):
    """Local backend: removing Ben from the built Berlin day deletes his rows, photos and selfie and rewrites
    people.json; the episode keeps playing without his photos (none listed, none on a pole, no award proof of his).
    The host's own person can't go, nor anyone while a build runs."""
    from conftest import berlin_day

    day_id = berlin_day()
    folder = store.day_dir(day_id)
    url = f"/api/days/{day_id}/people"
    ep = client.get(f"/api/days/{day_id}/episode").json()
    bens = {p["id"] for p in ep["photos"] if p["by"] == "ben"}
    assert bens and any(a["photo"] in bens for a in ep["awards"]["items"])
    client.get(f"/api/days/{day_id}/files/selfies/ben.jpg?w=64")   # a small copy, made by the file route
    assert list((folder / "out" / "thumbs").glob("*/selfies/ben.jpg"))

    r = client.delete(f"{url}/mia")
    assert r.status_code == 409 and "delete the day" in r.json()["detail"]
    assert client.delete(f"{url}/nobody").status_code == 404
    conn = store.connect()
    with conn:
        conn.execute("INSERT INTO jobs (id, day_id, kind, status, progress, error, created_at, updated_at) VALUES "
                     "('j1', ?, 'build', 'running', '{}', NULL, 'x', 'x')", (day_id,))
    assert client.delete(f"{url}/ben").status_code == 409
    with conn:
        conn.execute("UPDATE jobs SET status = 'done' WHERE id = 'j1'")
    conn.close()
    assert (folder / "photos" / "ben").is_dir() and (folder / "selfies" / "ben.jpg").is_file()

    r = client.delete(f"{url}/ben")
    assert r.status_code == 200 and r.json() == {"id": "ben", "files_deleted": True}
    assert not (folder / "photos" / "ben").exists() and not (folder / "selfies" / "ben.jpg").exists()
    assert not list((folder / "out" / "thumbs").glob("*/selfies/ben.jpg"))
    assert "ben" not in json.loads((folder / "people.json").read_text())
    with store.SqliteRepo() as r:
        assert r.person(day_id, "ben") is None and r.photos(day_id, "ben") == []
        assert {p["id"] for p in r.people(day_id)} == {"mia", "jonas", "lea"} and r.photos(day_id, "jonas")
    assert client.get(f"/api/days/{day_id}").json()["host_person"] == "mia"

    after = client.get(f"/api/days/{day_id}/episode").json()
    shown = {p["id"] for p in after["photos"]}
    assert shown == {p["id"] for p in ep["photos"]} - bens
    on_poles = [i for pl in after["places"] for po in pl["poles"] for i in po["photos"]]
    assert on_poles and set(on_poles) <= shown and all(pl["poles"] for pl in after["places"])
    assert all(a["photo"] is None or a["photo"] in shown for a in after["awards"]["items"])


needs_face_models = pytest.mark.skipif(not (REPO / "backend" / "services" / "models" / "face_recognition_sface_2021dec.onnx").is_file(),
                                       reason="face models missing (backend/services/README.md)")


@needs_face_models
def test_faces_found_at_upload_fit_the_stored_copy(client):
    """The faces are found on the full-size original at upload, which a phone stores sideways plus an EXIF Orientation.
    Their boxes must land on the face in the stored upright 1024 px copy, and the embedding must be of an upright face
    (it matches the selfie). The stored rows never hand the embeddings to the browser."""
    import cv2
    import numpy as np

    from services.faces import SFACE_COSINE, FaceMatcher
    from services.photos import exif_segment, write_exif

    day = make_day(client)
    add_person(client, day["id"], name="Ben", color="tangerine")
    selfie = cv2.imread(str(BERLIN / "selfies" / "mia.jpg"))   # 896 x 1200
    upright = np.full((3000, 2250, 3), 200, np.uint8)            # the photo as seen, face small and off to the left
    face = cv2.resize(selfie, (448, 600), interpolation=cv2.INTER_AREA)
    upright[300:900, 150:598] = face
    sideways = cv2.rotate(upright, cv2.ROTATE_90_COUNTERCLOCKWISE)   # as the camera wrote it; Orientation 6 turns it back
    ok, buf = cv2.imencode(".jpg", sideways, [cv2.IMWRITE_JPEG_QUALITY, 95])
    upload = write_exif(buf.tobytes(), exif_segment("Apple", "iPhone 15", "2026:07:04 14:03:12", "-04:00", None, orientation=6))
    r = client.post(f"/api/days/{day['id']}/people/ben/photos", files=[("files", ("IMG_0002.jpg", upload, "image/jpeg"))])
    p = r.json()["added"][0]
    assert "faces" not in p and "embedding" not in r.text

    with store.SqliteRepo() as repo:
        faces = repo.photo_faces(day["id"])[p["file"]]
    assert len(faces) == 1 and len(faces[0]["embedding"]) == 128
    stored = cv2.imread(str(store.day_dir(day["id"]) / p["file"]))
    h, w = stored.shape[:2]
    assert (h, w) == (1024, 768)
    fm = FaceMatcher()
    found = max(fm.detect(stored), key=lambda f: f[2] * f[3])   # the face, found again on the stored copy
    x, y, bw, bh = faces[0]["box"]
    assert abs(x * w - found[0]) < 6 and abs(y * h - found[1]) < 6 and abs(bw * w - found[2]) < 6 and abs(bh * h - found[3]) < 6
    assert x < 0.3 and y < 0.3   # top-left of the upright photo: not turned the wrong way
    fm.enroll("mia", BERLIN / "selfies" / "mia.jpg")
    assert fm.match_stored(faces)[0]["sim"] >= SFACE_COSINE

    # the build's faces.json (written into the day folder for a build) goes with Ben when he is removed
    from dayfolder import Workdir

    folder = Workdir(day["id"]).path
    assert list(json.loads((folder / "faces.json").read_text())) == [p["file"]]
    assert client.delete(f"/api/days/{day['id']}/people/ben").status_code == 200
    assert not (folder / "faces.json").exists()
