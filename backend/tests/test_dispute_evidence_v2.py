# Dispute Evidence PDF v2: executive summary, stripe details, legal entities, evidence-data exports
import os
import subprocess
import tempfile
import pytest
import requests

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')
if not BASE_URL:
    for line in open('/app/frontend/.env'):
        if line.startswith('REACT_APP_BACKEND_URL='):
            BASE_URL = line.split('=', 1)[1].strip().rstrip('/')

SIDS = ["cs_live_TESThist", "cs_live_TESTdisp", "cs_test_TESTnew", "cs_test_TESTnouse"]
_cache = {}


@pytest.fixture(scope="module")
def s():
    ss = requests.Session()
    r = ss.post(f"{BASE_URL}/api/auth/login", json={"email": "admin@cartoonix.ro", "password": "Admin#Test2026"})
    if r.status_code != 200:
        pytest.skip("admin login failed")
    ss.headers["Authorization"] = f"Bearer {r.json()['token']}"
    return ss


def pdf(s, sid, refresh=False):
    if sid in _cache and not refresh:
        return _cache[sid]
    r = s.get(f"{BASE_URL}/api/admin/donations/{sid}/dispute-evidence", timeout=120)
    assert r.status_code == 200, r.text[:300]
    assert r.headers["content-type"].startswith("application/pdf")
    f = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
    f.write(r.content); f.close()
    txt = subprocess.run(["pdftotext", "-layout", f.name, "-"], capture_output=True, text=True).stdout
    pages = txt.split("\f")
    info = subprocess.run(["pdfinfo", f.name], capture_output=True, text=True).stdout
    npages = int([l for l in info.splitlines() if l.startswith("Pages:")][0].split()[1])
    _cache[sid] = (txt, pages, npages)
    return _cache[sid]


@pytest.mark.parametrize("sid", SIDS)
def test_pdf_basic(s, sid):
    txt, pages, n = pdf(s, sid)
    assert "Executive Summary" in txt
    print(sid, "pages", n)


def test_nouse(s):
    txt, _, _ = pdf(s, "cs_test_TESTnouse")
    assert "No account activity was recorded after the credit" in " ".join(txt.split())


def test_hist(s):
    txt, _, _ = pdf(s, "cs_live_TESThist")
    assert "Not available – historical record" in " ".join(txt.split())
    assert "legacy" in txt.lower()


def test_disp(s):
    txt, _, _ = pdf(s, "cs_live_TESTdisp")
    assert "Reconciliation note" in txt
    assert "fraudulent" in txt


def test_new(s):
    txt, pages, n = pdf(s, "cs_test_TESTnew")
    flat = " ".join(txt.split())
    assert "5 Event Keys" in flat
    assert "Avatar Moș Crăciun" in flat
    real = [p for p in pages if p.strip()]
    for i, p in enumerate(real):
        assert "Stripe transaction: pi_TESTn" in " ".join(p.split()), f"page {i+1} missing header"
    assert "Could not retrieve" in flat or "Stripe live lookup" in flat


def test_evidence_records_csv(s):
    r = s.get(f"{BASE_URL}/api/admin/donations/cs_test_TESTnew/evidence-data?kind=records")
    assert r.status_code == 200
    assert "text/csv" in r.headers["content-type"]
    assert "record_type" in r.text and "payment" in r.text


def test_evidence_stripe_json(s):
    r = s.get(f"{BASE_URL}/api/admin/donations/cs_live_TESTdisp/evidence-data?kind=stripe", timeout=60)
    assert r.status_code == 200
    j = r.json()
    for k in ("stripe", "disputes", "ids_origin"):
        assert k in j


def test_evidence_response(s):
    r = s.get(f"{BASE_URL}/api/admin/donations/cs_live_TESTdisp/evidence-data?kind=response", timeout=60)
    assert r.status_code == 200
    t = r.json()["text"]
    assert t.startswith("Dear Stripe Disputes Team")
    print(t)


def test_evidence_unknown_404(s):
    r = s.get(f"{BASE_URL}/api/admin/donations/cs_test_NOPE_x/evidence-data?kind=records")
    assert r.status_code == 404


def test_requires_admin():
    r = requests.get(f"{BASE_URL}/api/admin/donations/cs_test_TESTnew/dispute-evidence")
    assert r.status_code in (401, 403)


def test_legal_entities_roundtrip(s):
    orig = s.get(f"{BASE_URL}/api/admin/settings/legal-entities").json()
    print("orig", orig)
    try:
        body = {k: "" for k in ("stripe_merchant", "platform_operator", "invoice_issuer", "platform_name", "platform_url")}
        body.update({"platform_url": "https://cartoonix.ro", "platform_operator": "TEST Operator SRL"})
        r = s.post(f"{BASE_URL}/api/admin/settings/legal-entities", json=body)
        assert r.status_code == 200
        g = s.get(f"{BASE_URL}/api/admin/settings/legal-entities").json()
        assert g["platform_operator"] == "TEST Operator SRL"
        txt, _, _ = pdf(s, "cs_test_TESTnew", refresh=True)
        flat = " ".join(txt.split())
        assert "TEST Operator SRL" in flat
        assert "https://cartoonix.ro" in flat
    finally:
        r = s.post(f"{BASE_URL}/api/admin/settings/legal-entities", json={k: "" for k in ("stripe_merchant", "platform_operator", "invoice_issuer", "platform_name", "platform_url")})
        assert r.status_code == 200
        print("restored", r.json())
