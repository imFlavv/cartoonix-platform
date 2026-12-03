# Iteration 19: Christmas avatars in limited shop + /spin page admin toggle
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
SNOW = "/xmas/avatar-snowman.svg"
SQUIRT = "/xmas/avatar-squirtle.svg"


@pytest.fixture(scope="module")
def client():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login", json={"email": "admin@cartoonix.ro", "password": "CartoonixAdmin2026!"})
    if r.status_code != 200:
        pytest.skip("login failed")
    d = r.json()
    s.headers.update({"Authorization": f"Bearer {d.get('token') or d.get('access_token')}"})
    me = s.get(f"{BASE_URL}/api/auth/me").json()
    s.original_avatar = me.get("avatar")
    yield s
    s.post(f"{BASE_URL}/api/admin/spin-page", json={"enabled": False})


def _shop(c):
    r = c.get(f"{BASE_URL}/api/rewards")
    assert r.status_code == 200
    return r.json()["shop"]


# Shop catalog
def test_limited_avatars(client):
    lim = [i for i in _shop(client) if i["category"] == "limited"]
    ids = {i["id"] for i in lim}
    assert "avatar_xmas_snowman" in ids and "avatar_xmas_squirtle" in ids
    assert not any("halloween" in (i.get("img") or "") or "Halloween" in i["title"] for i in lim)
    assert len([i for i in lim if i["kind"] == "frame"]) == 4
    for i in lim:
        if i["kind"] == "avatar":
            assert i["cost"] == 50


def test_svg_assets_served():
    for p in (SNOW, SQUIRT):
        r = requests.get(f"{BASE_URL}{p}")
        assert r.status_code == 200
        assert "svg" in r.headers.get("content-type", "") or r.text.lstrip().startswith("<")
        assert "<animate" in r.text or "@keyframes" in r.text or "animation" in r.text


# Purchase + equip
def test_buy_and_equip_snowman(client):
    me = client.get(f"{BASE_URL}/api/auth/me").json()
    if SNOW not in (me.get("event_avatars") or []):
        r = client.post(f"{BASE_URL}/api/shop/purchase", json={"item_id": "avatar_xmas_snowman"})
        assert r.status_code == 200, r.text
        assert r.json()["granted"]["avatar"] == SNOW
    me = client.get(f"{BASE_URL}/api/auth/me").json()
    assert SNOW in me.get("event_avatars", [])
    r = client.put(f"{BASE_URL}/api/auth/avatar", json={"avatar": SNOW})
    assert r.status_code == 200
    assert client.get(f"{BASE_URL}/api/auth/me").json()["avatar"] == SNOW
    # second purchase rejected
    r2 = client.post(f"{BASE_URL}/api/shop/purchase", json={"item_id": "avatar_xmas_snowman"})
    assert r2.status_code == 400


def test_equip_not_owned_squirtle_403(client):
    me = client.get(f"{BASE_URL}/api/auth/me").json()
    if SQUIRT in (me.get("event_avatars") or []):
        pytest.skip("admin already owns squirtle")
    r = client.put(f"{BASE_URL}/api/auth/avatar", json={"avatar": SQUIRT})
    assert r.status_code == 403


# Spin page toggle
def test_spin_default_off(client):
    client.post(f"{BASE_URL}/api/admin/spin-page", json={"enabled": False})
    assert requests.get(f"{BASE_URL}/api/settings/spin-page").json() == {"enabled": False}
    r = client.post(f"{BASE_URL}/api/spin")
    assert r.status_code == 403


def test_spin_toggle_on_then_off(client):
    r = client.post(f"{BASE_URL}/api/admin/spin-page", json={"enabled": True})
    assert r.status_code == 200 and r.json()["enabled"] is True
    assert requests.get(f"{BASE_URL}/api/settings/spin-page").json()["enabled"] is True
    r = client.post(f"{BASE_URL}/api/spin")
    assert r.status_code != 403, r.text
    r = client.post(f"{BASE_URL}/api/admin/spin-page", json={"enabled": False})
    assert r.json()["enabled"] is False
    assert requests.get(f"{BASE_URL}/api/settings/spin-page").json()["enabled"] is False


def test_admin_spin_page_requires_auth():
    r = requests.post(f"{BASE_URL}/api/admin/spin-page", json={"enabled": True})
    assert r.status_code in (401, 403)
    r = requests.post(f"{BASE_URL}/api/admin/spin-page", json={"enabled": True}, headers={"Authorization": "Bearer bad"})
    assert r.status_code in (401, 403)
    assert requests.get(f"{BASE_URL}/api/settings/spin-page").json()["enabled"] is False
