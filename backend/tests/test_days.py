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
    assert r.json() == {"id": "mia", "name": "Mia", "pronouns": "she/her", "color": "fuchsia", "has_selfie": False,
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
    assert (store.day_dir(day["id"]) / "selfies" / "mia.jpg").read_bytes() == jpeg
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

    # same name, other bytes: kept as -2; same bytes again: skipped
    r = client.post(f"/api/days/{day['id']}/people/ben/photos", files=[
        ("files", (BEN_PHOTO.name, jpeg + b"\0", "image/jpeg")),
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
    assert r.status_code == 200 and r.content == jpeg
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
    # a portrait photo, 900 x 1200, bigger than the thumbnail
    ok, buf = cv2.imencode(".jpg", np.full((1200, 900, 3), 128, np.uint8))
    p = client.post(f"/api/days/{day['id']}/people/ben/photos", files=[("files", ("tall.jpg", buf.tobytes(), "image/jpeg"))]).json()["added"][0]
    r = client.get(p["url"] + "?w=300")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    img = cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_COLOR)
    assert img.shape[:2] == (400, 300)
    cached = store.day_dir(day["id"]) / "out" / "thumbs" / "300" / p["file"]
    assert cached.is_file() and cached.read_bytes() == r.content
    # narrower than asked: the photo as it is
    assert client.get(p["url"] + "?w=2000").content == buf.tobytes()
    assert client.get(p["url"] + "?w=5").status_code == 422
    # the same path checks as without w
    assert client.get(f"/api/days/{day['id']}/files/%2e%2e%2f%2e%2e%2fapp.db?w=300").status_code == 403
    assert client.get(f"/api/days/{day['id']}/files/photos/ben/missing.jpg?w=300").status_code == 404
    (store.day_dir(day["id"]) / "notes.txt").write_text("hi")
    assert client.get(f"/api/days/{day['id']}/files/notes.txt?w=300").status_code == 415


@pytest.mark.skipif(not (BERLIN / "photos").is_dir(), reason="testdata/berlin-day is missing")
def test_import_berlin(client):
    r = client.post("/api/days/import/berlin")
    assert r.status_code == 201, r.text
    day = r.json()
    assert day["id"].startswith("berlin-test-day-")
    assert day["host_person"] == "mia" and day["genre"] == "nature" and day["date"] == "2026-07-18"
    people = {p["id"]: p for p in day["people"]}
    assert set(people) == {"mia", "jonas", "ben", "lea"}
    assert all(p["has_selfie"] and p["consent"] for p in people.values())
    assert people["lea"]["pronouns"] == "they/them" and people["mia"]["color"] == "fuchsia"
    assert sum(p["photo_count"] for p in people.values()) == 34
    assert len(client.get(f"/api/days/{day['id']}/photos").json()) == 34
    folder = store.day_dir(day["id"])
    assert not (folder / "raw").exists() and not (folder / "refs").exists()
    if (BERLIN / "out").is_dir():
        assert (folder / "out").is_dir() and "warning" not in day
        assert sorted(p.name for p in (folder / "out").iterdir()) == sorted(p.name for p in (BERLIN / "out").iterdir())
    else:
        assert "warning" in day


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
