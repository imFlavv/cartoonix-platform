# Spin: Halloween avatar + Santa avatar as separate prizes (iteration 23)
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
DEFAULT = {"retry": 12, "p5": 20, "key": 15, "letter": 25, "p10": 12, "p15": 7, "p50": 4, "plus": 2,
           "avatar_special": 3, "avatar_santa": 2, "frame_cat": 2, "frame_globe": 2}
HW = "/avatars/halloween-castle-pumpkin.gif"


@pytest.fixture(scope="module")
def c():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login", json={"email": "admin@cartoonix.ro", "password": "CartoonixAdmin2026!"})
    if r.status_code != 200:
        pytest.skip("login failed")
    d = r.json()
    s.headers.update({"Authorization": f"Bearer {d.get('token') or d.get('access_token')}"})
    yield s
    s.post(f"{BASE_URL}/api/admin/spin-config", json={"weights": DEFAULT})


def force(c, key):
    w = {k: 0 for k in DEFAULT}
    w[key] = 100
    assert c.post(f"{BASE_URL}/api/admin/spin-config", json={"weights": w}).status_code == 200


def test_segments(c):
    d = c.get(f"{BASE_URL}/api/spin").json()
    labels = [s["label"] for s in d["segments"]]
    assert len(labels) == 13
    assert "Avatar Halloween" in labels and "Avatar Moș Crăciun" in labels
    assert d["enabled"] is True


def test_config(c):
    d = c.get(f"{BASE_URL}/api/admin/spin-config").json()
    for k in ("avatar_special", "avatar_santa", "letter", "frame_cat", "frame_globe"):
        assert k in d["order"] and k in d["weights"]


def test_halloween_spin_and_claim(c):
    force(c, "avatar_special")
    r = c.post(f"{BASE_URL}/api/spin")
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    assert res["type"] == "avatar" and res["key"] == "avatar_special" and res["avatar_path"] == HW
    rw = c.get(f"{BASE_URL}/api/rewards").json()
    claims = rw if isinstance(rw, list) else (rw.get("claims") or rw.get("items") or [])
    pending = [x for x in claims if x.get("kind") == "avatar_unlock" and x.get("avatar_path") == HW and not x.get("unlocked")]
    assert pending, f"no pending HW claim in {str(rw)[:300]}"
    cr = c.post(f"{BASE_URL}/api/rewards/claim-avatar", json={"claim_id": pending[0]["id"]})
    assert cr.status_code == 200
    assert HW in cr.json()["user"].get("event_avatars", [])
    assert c.post(f"{BASE_URL}/api/rewards/claim-avatar", json={"claim_id": pending[0]["id"]}).status_code == 400


def test_santa_spin(c):
    force(c, "avatar_santa")
    r = c.post(f"{BASE_URL}/api/spin")
    assert r.status_code == 200
    res = r.json()["result"]
    assert res["type"] == "avatar" and res["key"] == "avatar_santa" and "Santa" in res["avatar_path"]
    me = c.get(f"{BASE_URL}/api/auth/me").json()
    assert res["avatar_path"] in me.get("event_avatars", [])


def test_restore(c):
    r = c.post(f"{BASE_URL}/api/admin/spin-config", json={"weights": DEFAULT})
    assert r.json()["weights"] == DEFAULT
    assert c.get(f"{BASE_URL}/api/admin/spin-config").json()["weights"] == DEFAULT
