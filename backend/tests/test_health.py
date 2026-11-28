import store


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "version": "0.1", "db": "ok"}


def test_init_creates_db_and_tables(client):
    assert store.db_path().exists()
    conn = store.connect()
    names = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    conn.close()
    assert {"days", "people", "photos", "jobs"} <= names


def test_day_dir_layout(client, tmp_path):
    assert store.day_dir("abc") == tmp_path / "data" / "days" / "abc"
