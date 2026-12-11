# PDF generation (reportlab self-heal) regression: dispute evidence + NIX audit PDF export
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")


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


def _paid_session(admin):
    r = admin.get(f"{BASE_URL}/api/admin/donations")
    assert r.status_code == 200, r.text[:300]
    data = r.json()
    items = data if isinstance(data, list) else (data.get("donations") or data.get("items") or [])
    for d in items:
        if (d.get("payment_status") or d.get("status")) == "paid" and d.get("session_id"):
            return d["session_id"]
    pytest.skip("no paid donation found")


def test_dispute_evidence_pdf(admin):
    sid = _paid_session(admin)
    r = admin.get(f"{BASE_URL}/api/admin/donations/{sid}/dispute-evidence", timeout=180)
    assert r.status_code == 200, r.text[:300]
    assert r.headers["content-type"].startswith("application/pdf")
    assert r.content[:4] == b"%PDF"


def test_audit_export_pdf(admin):
    r = admin.get(f"{BASE_URL}/api/admin/nix-audit/export", params={"format": "pdf"}, timeout=180)
    assert r.status_code == 200, r.text[:300]
    assert r.headers["content-type"].startswith("application/pdf")
    assert r.content[:4] == b"%PDF"


def test_dispute_unauth():
    r = requests.get(f"{BASE_URL}/api/admin/nix-audit/export?format=pdf")
    assert r.status_code in (401, 403)
