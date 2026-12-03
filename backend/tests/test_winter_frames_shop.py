# Winter limited-edition frames: shop catalog, retired frames, equip lock (iteration 18)
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
ART = "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/"
NEW = {
    "frame_xmas_lights": ART + "9cace94f7bcc0595_animated.png",
    "frame_snowy_pinecones": ART + "2388f12772a3abc0_animated.png",
    "frame_lofi_headphones": ART + "bbb577b34d856dca_animated.png",
    "frame_snow_leopard": ART + "1805bf3da20fdbe0_animated.png",
}
OLD_KEYS = ["frame_pumpkin_ring", "frame_zombie_hands", "frame_witch_moon", "frame_robin_wreath", "frame_autumn_cat"]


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


def _shop(c):
    r = c.get(f"{BASE_URL}/api/rewards")
    assert r.status_code == 200
    return r.json()["shop"]


def test_limited_only_new_frames(client):
    limited = [i for i in _shop(client) if i["category"] == "limited" and i["kind"] == "frame"]
    assert {i["id"] for i in limited} == set(NEW)
    for i in limited:
        assert i["cost"] == 50 and i["max_per_user"] == 1 and i["window_hours"] == 0
        assert i["frame"] == NEW[i["id"]] and i["img"].startswith("https://")


def test_old_keys_not_listed(client):
    ids = {i["id"] for i in _shop(client)}
    assert not ids.intersection(OLD_KEYS)


@pytest.mark.parametrize("key", OLD_KEYS)
def test_purchase_old_key_404(client, key):
    r = client.post(f"{BASE_URL}/api/shop/purchase", json={"item_id": key})
    assert r.status_code == 404


def test_new_frame_images_load():
    for url in NEW.values():
        r = requests.get(url, timeout=20)
        assert r.status_code == 200
        assert b"acTL" in r.content[:4096] or b"acTL" in r.content, f"not APNG: {url}"


def test_equip_not_owned_new_frame_403(client):
    owned = client.get(f"{BASE_URL}/api/auth/me").json().get("frames_unlocked") or []
    not_owned = [u for u in NEW.values() if u not in owned]
    if not not_owned:
        pytest.skip("all new frames owned")
    r = client.put(f"{BASE_URL}/api/auth/avatar-frame", json={"frame": not_owned[0]})
    assert r.status_code == 403


@pytest.mark.parametrize("frame", ["/frames/robin-wreath.png", "/frames/autumn-cat.png"])
def test_retired_owned_still_equippable(client, frame):
    if frame not in (client.get(f"{BASE_URL}/api/auth/me").json().get("frames_unlocked") or []):
        pytest.skip("not owned")
    r = client.put(f"{BASE_URL}/api/auth/avatar-frame", json={"frame": frame})
    assert r.status_code == 200 and r.json()["avatar_frame"] == frame
