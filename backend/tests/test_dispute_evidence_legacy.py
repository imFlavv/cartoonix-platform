# Dispute evidence PDF for legacy (historical) donations + regression for new sandbox donation
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
LEGACY_SID = "cs_live_legacyTEST"
PAID_SID = os.environ.get("PAID_SESSION_ID", "cs_test_a0XrZx8CStEfIWlv4BiLe4ClzQ6Gt9ZqGqvPyJSGoMKyYDafYVp2sJuyok")


@pytest.fixture(scope="module")
def admin():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login", json={"email": "admin@cartoonix.ro", "password": "Admin#Test2026"})
    if r.status_code != 200:
        pytest.skip("admin login failed")
    tok = r.json().get("token") or r.json().get("access_token")
    if tok:
        s.headers["Authorization"] = f"Bearer {tok}"
    return s


def test_legacy_dispute_pdf(admin):
    r = admin.get(f"{BASE_URL}/api/admin/donations/{LEGACY_SID}/dispute-evidence", timeout=60)
    assert r.status_code == 200, r.text[:500]
    assert r.headers["content-type"].startswith("application/pdf")
    assert r.content[:4] == b"%PDF"
    assert len(r.content) > 2000


def test_new_donation_dispute_pdf(admin):
    r = admin.get(f"{BASE_URL}/api/admin/donations/{PAID_SID}/dispute-evidence", timeout=60)
    assert r.status_code == 200, r.text[:500]
    assert r.content[:4] == b"%PDF"


def test_unknown_donation_404_detail(admin):
    r = admin.get(f"{BASE_URL}/api/admin/donations/cs_TEST_nope/dispute-evidence")
    assert r.status_code == 404
    assert r.json()["detail"]


def test_requires_admin():
    r = requests.get(f"{BASE_URL}/api/admin/donations/{LEGACY_SID}/dispute-evidence")
    assert r.status_code in (401, 403)
