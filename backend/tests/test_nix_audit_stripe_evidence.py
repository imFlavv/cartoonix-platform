# NIX audit log, Stripe donation security/idempotency, dispute evidence, reconcile, access control
import os
import subprocess
import uuid

import bcrypt
import pytest
import requests
from pymongo import MongoClient

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")
if not BASE_URL:
    with open("/app/frontend/.env") as f:
        for line in f:
            if line.startswith("REACT_APP_BACKEND_URL="):
                BASE_URL = line.split("=", 1)[1].strip().rstrip("/")
API = f"{BASE_URL}/api"
ADMIN = {"email": "admin@cartoonix.ro", "password": "Admin#Test2026"}


def _mongo():
    from dotenv import dotenv_values
    env = dotenv_values("/app/backend/.env")
    # backend/.env currently has no MONGO_URL/DB_NAME; server.py falls back to these defaults
    return MongoClient(env.get("MONGO_URL") or os.environ.get("MONGO_URL") or "mongodb://localhost:27017")[
        env.get("DB_NAME") or os.environ.get("DB_NAME") or "cartoonix"]


@pytest.fixture(scope="module")
def db():
    return _mongo()


@pytest.fixture(scope="module")
def admin_s():
    s = requests.Session()
    r = s.post(f"{API}/auth/login", json=ADMIN)
    if r.status_code != 200:
        pytest.skip(f"admin login failed {r.status_code}")
    tok = r.json().get("token") or r.json().get("access_token")
    s.headers.update({"Authorization": f"Bearer {tok}"})
    return s


@pytest.fixture(scope="module")
def admin_me(admin_s):
    return admin_s.get(f"{API}/auth/me").json()


@pytest.fixture(scope="module")
def user_s(db):
    """TEST_ non-admin user created directly in Mongo; deleted afterwards."""
    email = f"test_nixaudit_{uuid.uuid4().hex[:8]}@example.com"
    pw = "TestPass#123"
    uid = str(uuid.uuid4())
    db.users.insert_one({"id": uid, "email": email, "name": "TEST_audit", "nickname": "TEST_audit",
                         "password_hash": bcrypt.hashpw(pw.encode(), bcrypt.gensalt()).decode(),
                         "email_verified": True, "role": "user", "points": 0, "spins": 0,
                         "created_at": "2026-12-01T00:00:00+00:00"})
    s = requests.Session()
    r = s.post(f"{API}/auth/login", json={"email": email, "password": pw})
    tok = (r.json() or {}).get("token") if r.status_code == 200 else None
    if tok:
        s.headers.update({"Authorization": f"Bearer {tok}"})
    yield s, tok
    db.users.delete_one({"id": uid})


@pytest.fixture(scope="module")
def pending_donation(admin_s, db):
    r = admin_s.post(f"{API}/payments/donate", json={"amount": 10, "origin_url": BASE_URL})
    assert r.status_code == 200, r.text
    d = r.json()
    assert "checkout.stripe.com" in d["checkout_url"]
    yield d
    # cleanup: only the session we created, only if still unpaid
    db.payment_transactions.delete_one({"session_id": d["session_id"], "payment_status": "pending"})


# --- Security: forged webhooks must not credit ---
class TestForgedWebhook:
    @pytest.mark.parametrize("path", ["/webhook/stripe", "/stripe/webhook"])
    def test_forged_completed_event_no_credit(self, admin_s, db, pending_donation, path):
        sid = pending_donation["session_id"]
        before = admin_s.get(f"{API}/auth/me").json().get("points")
        evt = f"evt_forged_{uuid.uuid4().hex[:12]}"
        body = {"id": evt, "type": "checkout.session.completed",
                "data": {"object": {"id": sid, "payment_status": "paid", "status": "complete",
                                    "amount_total": 1000, "metadata": {"user_id": admin_s.get(f"{API}/auth/me").json().get("id")}}}}
        r = requests.post(f"{API}{path}", json=body, headers={"Stripe-Signature": "t=1,v1=deadbeef"})
        print(path, r.status_code, r.text[:200])
        assert r.status_code in (200, 400)
        rec = db.payment_transactions.find_one({"session_id": sid})
        assert rec["payment_status"] == "pending"
        after = admin_s.get(f"{API}/auth/me").json().get("points")
        assert after == before
        assert db.nix_audit_log.count_documents({"purchase_id": sid}) == 0
        db.stripe_webhook_events.delete_one({"event_id": evt})

    def test_garbage_webhook_400(self):
        r = requests.post(f"{API}/stripe/webhook", data=b"not json", headers={"Stripe-Signature": "x"})
        assert r.status_code == 400
        r = requests.post(f"{API}/stripe/webhook", json={"id": "nope", "type": "x"})
        assert r.status_code == 400

    def test_status_pending_and_unknown(self, admin_s, pending_donation):
        r = requests.get(f"{API}/payments/status/{pending_donation['session_id']}")
        assert r.status_code == 200
        assert r.json()["payment_status"] == "pending"
        assert requests.get(f"{API}/payments/status/cs_test_unknown").status_code == 404

    def test_donation_amount_out_of_range(self, admin_s):
        assert admin_s.post(f"{API}/payments/donate", json={"amount": 5, "origin_url": BASE_URL}).status_code == 400


# --- Access control: admin endpoints ---
ADMIN_GETS = ["/admin/nix-audit", "/admin/nix-audit/verify", "/admin/nix-audit/export?format=csv",
              "/admin/nix-audit/export?format=pdf", "/admin/donations", "/admin/donations/export",
              "/admin/donations/cs_test_x/dispute-evidence"]


class TestAccess:
    @pytest.mark.parametrize("p", ADMIN_GETS)
    def test_anon_and_user_denied(self, user_s, p):
        assert requests.get(f"{API}{p}").status_code in (401, 403)
        s, tok = user_s
        assert tok, "non-admin login failed"
        assert s.get(f"{API}{p}").status_code in (401, 403)

    def test_reconcile_denied(self, user_s):
        s, _ = user_s
        assert requests.post(f"{API}/admin/stripe/reconcile", json={"dry_run": True}).status_code in (401, 403)
        assert s.post(f"{API}/admin/stripe/reconcile", json={"dry_run": True}).status_code in (401, 403)

    @pytest.mark.parametrize("method", ["put", "patch", "delete"])
    def test_no_edit_delete_audit(self, admin_s, method):
        r = getattr(admin_s, method)(f"{API}/admin/nix-audit/1", json={})
        assert r.status_code in (404, 405)
        r = getattr(admin_s, method)(f"{API}/admin/nix-audit", json={})
        assert r.status_code in (404, 405)


# --- Admin audit API ---
class TestAuditApi:
    def test_list_and_filters(self, admin_s):
        r = admin_s.get(f"{API}/admin/nix-audit?per_page=5")
        assert r.status_code == 200
        d = r.json()
        assert d["retention_days"] == 730
        for rec in d["records"]:
            assert "_id" not in rec and "hash" in rec and "op_id" in rec
        assert admin_s.get(f"{API}/admin/nix-audit?pi=pi_doesnotexist").json()["total"] == 0
        assert admin_s.get(f"{API}/admin/nix-audit?ch=ch_doesnotexist").json()["total"] == 0

    def test_exports(self, admin_s):
        c = admin_s.get(f"{API}/admin/nix-audit/export?format=csv")
        assert c.status_code == 200 and "text/csv" in c.headers["content-type"]
        assert "record_hash" in c.content.decode("utf-8-sig").splitlines()[0]
        p = admin_s.get(f"{API}/admin/nix-audit/export?format=pdf")
        assert p.status_code == 200 and p.content[:4] == b"%PDF"

    def test_verify(self, admin_s):
        r = admin_s.get(f"{API}/admin/nix-audit/verify")
        assert r.status_code == 200
        print(r.json())
        assert r.json()["ok"] is True

    def test_reconcile_dry_run(self, admin_s):
        r = admin_s.post(f"{API}/admin/stripe/reconcile", json={"dry_run": True})
        assert r.status_code == 200, r.text
        d = r.json()
        print({k: (v if not isinstance(v, list) else len(v)) for k, v in d.items()})
        assert d["dry_run"] is True and d["backup"] is None
        assert isinstance(d["matched"], list) and isinstance(d["ambiguous"], list)


# --- Consumption logging: spin (key_use) and shop debit ---
class TestConsumption:
    def test_spin_key_use_logged(self, admin_s, admin_me):
        aid = admin_me["id"]
        g = admin_s.post(f"{API}/admin/users/{aid}/spins", json={"count": 2})
        assert g.status_code == 200, g.text
        r = admin_s.post(f"{API}/spin")
        assert r.status_code == 200, r.text
        recs = admin_s.get(f"{API}/admin/nix-audit?user={aid}&action=key_use&per_page=1").json()["records"]
        assert recs
        k = recs[0]
        print(k["product"], k["balance_before"], k["balance_after"], k["request"])
        assert k["asset"] == "KEY" and k["amount"] == -1
        assert k["balance_before"] - 1 == k["balance_after"]
        assert "reward" in k["product"] and k["purchase_id"].startswith("spn_")
        assert k["request"]["session_audit_id"].startswith("sess_")
        assert k["request"]["user_agent"]
        assert k["request"]["ip"]

    def test_shop_debit_logged(self, admin_s, admin_me):
        aid = admin_me["id"]
        pts = admin_s.get(f"{API}/auth/me").json().get("points", 0)
        if pts < 20:
            pytest.skip("not enough NIX")
        r = admin_s.post(f"{API}/shop/purchase", json={"item_id": "key_1"})
        if r.status_code == 400:
            pytest.skip(r.text)
        assert r.status_code == 200, r.text
        recs = admin_s.get(f"{API}/admin/nix-audit?user={aid}&action=debit&source=shop&per_page=1").json()["records"]
        d = recs[0]
        assert d["amount"] == -20 and d["balance_before"] - 20 == d["balance_after"]
        assert d["purchase_id"].startswith("shp_") and d["product"] == "Event Key"
        assert admin_s.get(f"{API}/auth/me").json()["points"] == pts - 20
