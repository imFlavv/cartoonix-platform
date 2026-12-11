# Stripe donation evidence: reconcile (single txn / user), idempotent status poll, webhook rejects, dispute PDF
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
PAID_SID = os.environ.get("PAID_SESSION_ID")  # a session paid with 4242 in this preview run


@pytest.fixture(scope="module")
def admin():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login", json={"email": "admin@cartoonix.ro", "password": "Admin#Test2026"})
    if r.status_code != 200:
        pytest.skip("admin login failed")
    s.headers["Authorization"] = f"Bearer {r.json()['token']}"
    s.uid = r.json()["user"].get("id")
    return s


def _points(s):
    return int(s.get(f"{BASE_URL}/api/auth/me").json().get("points", 0))


# Status poll idempotency: repeated polling never credits twice
def test_status_poll_idempotent(admin):
    if not PAID_SID:
        pytest.skip("no paid session")
    before = _points(admin)
    for _ in range(3):
        r = requests.get(f"{BASE_URL}/api/payments/status/{PAID_SID}")
        assert r.status_code == 200
        assert r.json()["payment_status"] == "paid"
    assert _points(admin) == before


def test_status_unknown_404():
    r = requests.get(f"{BASE_URL}/api/payments/status/cs_test_unknown_xyz")
    assert r.status_code == 404


# Webhook: unsigned junk body rejected
@pytest.mark.parametrize("path", ["/api/stripe/webhook", "/api/webhook/stripe"])
def test_webhook_rejects_junk(path):
    r = requests.post(f"{BASE_URL}{path}", data='{"foo":"bar"}', headers={"Content-Type": "application/json", "Stripe-Signature": "t=1,v1=bad"})
    assert r.status_code == 400


# Webhook replay with forged evt id + paid session id must not double credit
def test_webhook_forged_event_no_double_credit(admin):
    if not PAID_SID:
        pytest.skip("no paid session")
    before = _points(admin)
    body = {"id": "evt_TEST_forged_123", "type": "checkout.session.completed", "data": {"object": {"id": PAID_SID}}}
    r = requests.post(f"{BASE_URL}/api/stripe/webhook", json=body, headers={"Stripe-Signature": "t=1,v1=bad"})
    assert r.status_code in (200, 400)
    assert _points(admin) == before


# Reconcile one transaction that already has ids -> 'already'
def test_reconcile_single_paid_session(admin):
    if not PAID_SID:
        pytest.skip("no paid session")
    r = admin.post(f"{BASE_URL}/api/admin/stripe/reconcile", json={"dry_run": False, "session_id": PAID_SID}, timeout=60)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["processed"] == 1
    m = d["matched"][0]
    assert m["result"] in ("already", "matched")
    assert m["payment_intent_id"].startswith("pi_")
    assert m["charge_id"].startswith("ch_")


def test_reconcile_dry_run_single(admin):
    if not PAID_SID:
        pytest.skip("no paid session")
    r = admin.post(f"{BASE_URL}/api/admin/stripe/reconcile", json={"dry_run": True, "session_id": PAID_SID}, timeout=60)
    assert r.status_code == 200
    assert r.json()["dry_run"] is True


def test_reconcile_unknown_session(admin):
    r = admin.post(f"{BASE_URL}/api/admin/stripe/reconcile", json={"dry_run": True, "session_id": "cs_test_nope"}, timeout=60)
    assert r.status_code == 200
    d = r.json()
    assert d["processed"] == 0 and d["candidates"] == 0


# Per-user reconcile (dry run) finishes and returns structured result
def test_reconcile_user_dry_run(admin):
    r = admin.post(f"{BASE_URL}/api/admin/stripe/reconcile", json={"dry_run": True, "user_id": admin.uid}, timeout=90)
    assert r.status_code == 200, r.text
    d = r.json()
    for k in ("matched", "ambiguous", "errors", "candidates", "processed"):
        assert k in d
    assert d["processed"] <= 100


def test_reconcile_limit_capped(admin):
    r = admin.post(f"{BASE_URL}/api/admin/stripe/reconcile", json={"dry_run": True, "limit": 5000}, timeout=120)
    assert r.status_code == 200
    assert r.json()["processed"] <= 100


def test_reconcile_requires_admin():
    r = requests.post(f"{BASE_URL}/api/admin/stripe/reconcile", json={"dry_run": True})
    assert r.status_code in (401, 403)


# Admin donations list shows real pi_/ch_ and balances for the paid session
def test_admin_donations_row(admin):
    if not PAID_SID:
        pytest.skip("no paid session")
    r = admin.get(f"{BASE_URL}/api/admin/donations", params={"q": "admin@cartoonix.ro"})
    assert r.status_code == 200
    data = r.json()
    items = data.get("items") or data.get("donations") or data
    row = next((d for d in items if d.get("session_id") == PAID_SID), None)
    assert row, "paid session not in admin donations"
    assert (row.get("payment_intent_id") or row.get("stripe_payment_intent_id") or "").startswith("pi_")
    assert (row.get("charge_id") or row.get("stripe_charge_id") or "").startswith("ch_")
    assert row.get("stripe_url")


# Dispute evidence PDF
def test_dispute_evidence_pdf(admin):
    if not PAID_SID:
        pytest.skip("no paid session")
    paths = [f"/api/admin/donations/{PAID_SID}/dispute-evidence"]
    r = admin.get(f"{BASE_URL}{paths[0]}", timeout=60)
    if r.status_code in (404, 405):
        r = admin.post(f"{BASE_URL}{paths[0]}", timeout=60)
    assert r.status_code == 200, r.text[:200]
    assert r.content[:4] == b"%PDF"
