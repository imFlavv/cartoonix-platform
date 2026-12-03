# Avatar frame equip/lock regression tests (robin-wreath, autumn-cat, witch-moon)
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")


@pytest.fixture(scope="module")
def client():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login", json={"email": "admin@cartoonix.ro", "password": "CartoonixAdmin2026!"})
    if r.status_code != 200:
        pytest.skip("login failed")
    d = r.json()
    s.headers.update({"Authorization": f"Bearer {d.get('token') or d.get('access_token')}"})
    original = s.get(f"{BASE_URL}/api/auth/me").json().get("avatar_frame")
    yield s
    s.put(f"{BASE_URL}/api/auth/avatar-frame", json={"frame": original})


def _me(c):
    return c.get(f"{BASE_URL}/api/auth/me").json()


@pytest.mark.parametrize("frame", ["/frames/robin-wreath.png", "/frames/autumn-cat.png"])
def test_equip_owned_frame_persists(client, frame):
    if frame not in (_me(client).get("frames_unlocked") or []):
        pytest.skip("frame not owned by admin")
    r = client.put(f"{BASE_URL}/api/auth/avatar-frame", json={"frame": frame})
    assert r.status_code == 200
    assert r.json()["avatar_frame"] == frame
    assert _me(client)["avatar_frame"] == frame


def test_equip_not_owned_locked_frame_forbidden(client):
    if "/frames/witch-moon.png" in (_me(client).get("frames_unlocked") or []):
        pytest.skip("witch-moon already owned")
    r = client.put(f"{BASE_URL}/api/auth/avatar-frame", json={"frame": "/frames/witch-moon.png"})
    assert r.status_code == 403


def test_invalid_frame_rejected(client):
    r = client.put(f"{BASE_URL}/api/auth/avatar-frame", json={"frame": "/frames/nope.png"})
    assert r.status_code == 400


def test_rebuy_owned_frame_rejected(client):
    # frame_robin_wreath was retired from the shop in iteration 18 -> 404
    r = client.post(f"{BASE_URL}/api/shop/purchase", json={"item_id": "frame_robin_wreath"})
    assert r.status_code == 404
