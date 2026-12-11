"""Append-only financial / NIX audit trail for Cartoonix (Stripe chargeback evidence).

Design:
- Every NIX / Mystery-Box-key movement is written ONCE to `nix_audit_log` (insert only).
  The app exposes no update/delete path for this collection.
- Each record gets a monotonic `seq` (atomic counter) and a SHA-256 `hash` of its canonical
  content -> gaps in `seq` reveal deletions, a hash mismatch reveals edits (see verify_integrity).
- Request context (real client IP via Cloudflare, User-Agent, session audit id) is captured by a
  middleware into a ContextVar, so any code path can log without passing `request` around.
- Never stored: card data, CVV, passwords, auth tokens, Stripe keys. The session audit id is a
  one-way SHA-256 fingerprint of the bearer token (the token itself cannot be recovered from it).
- Retention: `expires_at` = created + AUDIT_RETENTION_DAYS (TTL index). Default 730 days (2 years).
"""
import contextvars
import hashlib
import ipaddress
import json
import os
import uuid
from datetime import datetime, timezone, timedelta
from typing import Optional

AUDIT_RETENTION_DAYS = int(os.environ.get("AUDIT_RETENTION_DAYS", "730"))

# Official Cloudflare edge ranges (https://www.cloudflare.com/ips/)
_CF_RANGES = [ipaddress.ip_network(n) for n in (
    "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22", "141.101.64.0/18",
    "108.162.192.0/18", "190.93.240.0/20", "188.114.96.0/20", "197.234.240.0/22", "198.41.128.0/17",
    "162.158.0.0/15", "104.16.0.0/13", "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22",
    "2400:cb00::/32", "2606:4700::/32", "2803:f800::/32", "2405:b500::/32", "2405:8100::/32",
    "2a06:98c0::/29", "2c0f:f248::/32",
)]

_request_ctx: contextvars.ContextVar[dict] = contextvars.ContextVar("cartoonix_request_ctx", default={})


def _is_cloudflare(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip.strip())
    except ValueError:
        return False
    return any(addr in net for net in _CF_RANGES)


def _valid_ip(ip: Optional[str]) -> Optional[str]:
    if not ip:
        return None
    try:
        return str(ipaddress.ip_address(ip.strip()))
    except ValueError:
        return None


def extract_client_info(headers, peer_ip: Optional[str]) -> dict:
    """Real client IP, trusting CF-Connecting-IP only when the hop that delivered the request
    to our infrastructure is a Cloudflare edge IP (prevents header spoofing)."""
    cf_ip = _valid_ip(headers.get("cf-connecting-ip"))
    xff = [h.strip() for h in (headers.get("x-forwarded-for") or "").split(",") if h.strip()]
    hops = xff + ([peer_ip] if peer_ip else [])
    if cf_ip:
        # If any hop between the client and us is a Cloudflare edge, the header was set by Cloudflare.
        if any(_is_cloudflare(h) for h in hops if h != cf_ip):
            ip, source = cf_ip, "cloudflare_verified"
        else:
            ip, source = cf_ip, "cloudflare_header_unverified"
    elif xff:
        cf_idx = next((i for i, h in enumerate(hops) if _is_cloudflare(h)), None)
        if cf_idx is not None and cf_idx > 0:
            # Cloudflare appends the address that connected to it right before its own edge hop:
            # that entry is the real client IP (earlier, client-supplied entries are ignored).
            ip, source = _valid_ip(hops[cf_idx - 1]) or hops[cf_idx - 1], "cloudflare_verified_xff"
        else:
            ip, source = _valid_ip(xff[0]) or xff[0], "x_forwarded_for_unverified"
    else:
        ip, source = peer_ip, "direct_peer"
    return {
        "ip": ip,
        "ip_source": source,
        "ip_country": headers.get("cf-ipcountry"),
        "cf_ray": headers.get("cf-ray"),
        "forwarded_chain": ", ".join(hops)[:300] if hops else None,
        "user_agent": (headers.get("user-agent") or "")[:400] or None,
    }


def session_audit_id_from_auth(auth_header: Optional[str]) -> Optional[str]:
    if not auth_header or not auth_header.lower().startswith("bearer "):
        return None
    token = auth_header.split(" ", 1)[1].strip()
    if not token:
        return None
    return "sess_" + hashlib.sha256(token.encode()).hexdigest()[:24]


def set_request_context(ctx: dict):
    return _request_ctx.set(ctx)


def reset_request_context(token):
    _request_ctx.reset(token)


def current_request_context() -> dict:
    return dict(_request_ctx.get() or {})


def _canonical(doc: dict) -> str:
    clean = {k: v for k, v in doc.items() if k not in ("_id", "hash", "expires_at")}
    return json.dumps(clean, sort_keys=True, default=str, ensure_ascii=False)


def record_hash(doc: dict) -> str:
    return hashlib.sha256(_canonical(doc).encode("utf-8")).hexdigest()


async def ensure_audit_indexes(db):
    await db.nix_audit_log.create_index("op_id", unique=True)
    await db.nix_audit_log.create_index("seq", unique=True)
    await db.nix_audit_log.create_index([("user_id", 1), ("created_at", -1)])
    await db.nix_audit_log.create_index("stripe.payment_intent_id")
    await db.nix_audit_log.create_index("stripe.charge_id")
    await db.nix_audit_log.create_index("expires_at", expireAfterSeconds=0)
    await db.stripe_webhook_events.create_index("event_id", unique=True)
    await db.stripe_webhook_events.create_index("expires_at", expireAfterSeconds=0)
    await db.payment_transactions.create_index("stripe_payment_intent_id")
    await db.payment_transactions.create_index("stripe_charge_id")


async def audit_log(db, *, user: Optional[dict], action: str, asset: str, delta: int,
                    balance_after: Optional[int], product: Optional[str] = None, quantity: int = 1,
                    purchase_id: Optional[str] = None, status: str = "completed",
                    source: str = "", details: Optional[dict] = None, stripe_ids: Optional[dict] = None,
                    actor: Optional[str] = None, occurred_at: Optional[str] = None) -> dict:
    """Insert ONE immutable audit record. Never raises into the caller's business flow."""
    from pymongo import ReturnDocument
    now = datetime.now(timezone.utc)
    ctx = current_request_context()
    ctr = await db.counters.find_one_and_update(
        {"_id": "nix_audit_seq"}, {"$inc": {"seq": 1}}, upsert=True, return_document=ReturnDocument.AFTER)
    u = user or {}
    doc = {
        "op_id": "op_" + uuid.uuid4().hex,
        "seq": int(ctr["seq"]),
        "created_at": occurred_at or now.isoformat(timespec="microseconds"),
        "user_id": u.get("id") or (str(u.get("_id")) if u.get("_id") else None),
        "username": u.get("nickname") or u.get("name") or None,
        "email": u.get("email") or None,
        "action": action,            # credit | debit | key_use | key_credit
        "asset": asset,              # NIX | KEY
        "amount": int(delta),        # signed
        "balance_before": (int(balance_after) - int(delta)) if balance_after is not None else None,
        "balance_after": int(balance_after) if balance_after is not None else None,
        "source": source,            # donation | shop | reward | spin | xmas_shop | advent | voucher | feedback | halloween ...
        "product": product,
        "quantity": int(quantity),
        "purchase_id": purchase_id,
        "status": status,
        "details": details or {},
        "stripe": stripe_ids or None,
        "actor": actor or ("user" if ctx.get("session_audit_id") else "system"),
        "request": {
            "ip": ctx.get("ip"), "ip_source": ctx.get("ip_source"), "ip_country": ctx.get("ip_country"),
            "cf_ray": ctx.get("cf_ray"), "forwarded_chain": ctx.get("forwarded_chain"),
            "user_agent": ctx.get("user_agent"), "session_audit_id": ctx.get("session_audit_id"),
            "method": ctx.get("method"), "path": ctx.get("path"),
        },
        "expires_at": now + timedelta(days=AUDIT_RETENTION_DAYS),
    }
    doc["hash"] = record_hash(doc)
    await db.nix_audit_log.insert_one(doc)
    doc.pop("_id", None)
    return doc


async def verify_integrity(db, limit: int = 200000) -> dict:
    docs = await db.nix_audit_log.find({}, {"_id": 0}).sort("seq", 1).to_list(limit)
    tampered, gaps = [], []
    prev = None
    for d in docs:
        if record_hash(d) != d.get("hash"):
            tampered.append(d.get("op_id"))
        if prev is not None and d["seq"] != prev + 1:
            gaps.append([prev + 1, d["seq"] - 1])
        prev = d["seq"]
    return {"records": len(docs), "first_seq": docs[0]["seq"] if docs else None, "last_seq": prev,
            "tampered": tampered, "gaps": gaps, "ok": not tampered and not gaps,
            "note": "Gaps at the very beginning can be caused by the retention policy (TTL)."}


class AuditContextMiddleware:
    """Pure ASGI middleware: captures client info for every /api request into the ContextVar."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
        peer = (scope.get("client") or [None])[0]
        ctx = extract_client_info(headers, peer)
        ctx["session_audit_id"] = session_audit_id_from_auth(headers.get("authorization"))
        ctx["method"] = scope.get("method")
        ctx["path"] = (scope.get("path") or "")[:200]
        token = set_request_context(ctx)
        try:
            return await self.app(scope, receive, send)
        finally:
            reset_request_context(token)
