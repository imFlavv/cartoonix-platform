from dotenv import load_dotenv
from pathlib import Path
import os
import json

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

from fastapi import FastAPI, APIRouter, HTTPException, Depends, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, EmailStr, Field
from typing import List, Optional
from datetime import datetime, timezone, timedelta
from bson import ObjectId
from fastapi.responses import StreamingResponse, Response
from oidc_provider import create_oidc_router, ensure_oidc_indexes
from nix_audit import AuditContextMiddleware, audit_log, ensure_audit_indexes, verify_integrity, current_request_context
import logging
import bcrypt
import jwt
import hmac
import hashlib
import secrets
import uuid
import httpx
import stripe
import mimetypes
import re
import shutil
import subprocess
import asyncio
from urllib.parse import unquote
from emergentintegrations.payments.stripe.checkout import (
    StripeCheckout,
    CheckoutSessionRequest,
    CheckoutSessionResponse,
    CheckoutStatusResponse,
)

mongo_url = os.environ.get('MONGO_URL', 'mongodb://localhost:27017')
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ.get('DB_NAME', 'cartoonix')]

# JWT_SECRET must exist. If missing in the deploy .env, fall back to a generated one so the
# backend still boots (instead of crashing on import -> Cloudflare 520). Set it in .env for
# stable sessions across restarts.
JWT_SECRET = os.environ.get('JWT_SECRET')
if not JWT_SECRET:
    JWT_SECRET = secrets.token_urlsafe(48)
    logging.getLogger(__name__).warning("JWT_SECRET missing from environment — using a temporary one (sessions reset on restart). Set JWT_SECRET in .env!")
JWT_ALGORITHM = "HS256"

# ---------- Stripe (BYOK - own key) config ----------
# Accept both STRIPE_API_KEY and STRIPE_SECRET_KEY env names for flexibility.
STRIPE_API_KEY = os.environ.get("STRIPE_API_KEY") or os.environ.get("STRIPE_SECRET_KEY", "")
PLUS_PRICE_RON = float(os.environ.get("PLUS_PRICE_RON", "50"))
PLUS_CURRENCY = os.environ.get("PLUS_CURRENCY", "ron").lower()
# Mesaj afișat pe pagina de plată Stripe (deasupra butonului de plată). Editabil din .env.
PLUS_CHECKOUT_MESSAGE = os.environ.get(
    "PLUS_CHECKOUT_MESSAGE",
    "Plată unică — primești acces Cartoonix PLUS pe viață imediat după plată. 👑 Ai un cod? Adaugă-l mai sus.",
)

# ---------- Default avatar (used by admin global reset) ----------
DEFAULT_AVATAR = os.environ.get("DEFAULT_AVATAR", "/avatars/default-user.jpg")

# ---------- Jellyfin (Cartoonix TV) config ----------
def _jellyfin_conf():
    """Citește configul Jellyfin din environment la runtime (acceptă mai multe denumiri)."""
    url = (os.environ.get("JELLYFIN_URL") or os.environ.get("JELLYFIN_SERVER_URL") or "").strip().rstrip("/")
    key = (os.environ.get("JELLYFIN_API_KEY") or os.environ.get("JELLYFIN_SECRET_KEY")
           or os.environ.get("JELLYFIN_KEY") or os.environ.get("JELLYFIN_TOKEN") or "").strip()
    return url, key

# ---------- Media (VPS video library) config ----------
VIDEO_DIR = os.environ.get("VIDEO_DIR", "/media/videos")
STORAGE_DIR = os.environ.get("STORAGE_DIR", "/mnt/cartoonix-storage")
# Allowed media roots (url_key -> base dir). Videos keep their legacy /media/videos url.
MEDIA_ROOTS = [("videos", VIDEO_DIR), ("storage", STORAGE_DIR)]
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".wmv", ".flv", ".mpeg", ".mpg", ".ts"}
MEDIA_CHUNK_SIZE = 1024 * 1024  # 1 MB chunks for Range streaming


def _base_for_root(root_key: str):
    for k, b in MEDIA_ROOTS:
        if k == root_key:
            return os.path.realpath(b)
    return None

# ---------- Brevo (email OTP) config ----------
BREVO_API_KEY = os.environ.get("BREVO_API_KEY", "")
BREVO_SENDER_EMAIL = os.environ.get("BREVO_SENDER_EMAIL", "")
BREVO_SENDER_NAME = os.environ.get("BREVO_SENDER_NAME", "Cartoonix")
OTP_TTL_MINUTES = int(os.environ.get("OTP_TTL_MINUTES", "10"))
RESET_TTL_MINUTES = int(os.environ.get("RESET_TTL_MINUTES", "45"))
OTP_RESEND_COOLDOWN_SECONDS = 60
OTP_MAX_ATTEMPTS = 5

app = FastAPI()
api_router = APIRouter(prefix="/api")
security = HTTPBearer(auto_error=False)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ---------- helpers ----------
def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


# Legacy DBs (migrated from an older platform) may store the password hash under a
# different key than "password_hash". Check common aliases so existing users can log in.
LEGACY_HASH_FIELDS = ("password_hash", "password", "passwordHash", "hash", "pass", "senha", "parola")


def get_stored_hash(user: dict) -> str:
    for field in LEGACY_HASH_FIELDS:
        val = user.get(field)
        if val:
            return str(val)
    return ""


def verify_password(plain: str, hashed: str) -> bool:
    if not hashed:
        return False
    try:
        h = hashed.strip()
        # Normalize PHP bcrypt variants ($2y$ / $2x$) for python-bcrypt compatibility.
        if h.startswith("$2y$") or h.startswith("$2x$"):
            h = "$2b$" + h[4:]
        return bcrypt.checkpw(plain.encode("utf-8"), h.encode("utf-8"))
    except Exception:
        return False


def create_access_token(user_id: str, email: str) -> str:
    payload = {
        "sub": user_id,
        "email": email,
        "exp": datetime.now(timezone.utc) + timedelta(days=7),
        "type": "access",
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


# Short-lived token valid ONLY for approving an OIDC (Cartoonix Land) login while the site is closed.
def create_oidc_login_token(user_id: str) -> str:
    payload = {"sub": user_id, "exp": datetime.now(timezone.utc) + timedelta(minutes=10), "type": "oidc_login"}
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


# ---------- user schema compatibility helpers ----------
# Baza de producție folosește: id (UUID), nickname, avatar_url, subscription ("plus"/"free"),
# email_verified, last_active, presence_seconds. Aceste helpere fac codul compatibil cu ambele.
def uid_of(user: dict) -> str:
    return user.get("id") or str(user.get("_id", ""))


def user_name(user: dict) -> str:
    return user.get("nickname") or user.get("name") or ""


def user_avatar(user: dict) -> str:
    return user.get("avatar_url") or user.get("avatar") or ""


def user_is_plus(user: dict) -> bool:
    sub = user.get("subscription")
    if sub is not None:
        return str(sub).lower() == "plus"
    return bool(user.get("plus", False))


def user_is_donor(user: dict) -> bool:
    try:
        return int(user.get("points", 0) or 0) > 0
    except (TypeError, ValueError):
        return False


MUTE_DURATIONS = {"5m": 5, "10m": 10, "15m": 15, "1h": 60, "24h": 60 * 24, "perm": None}
# Duratele permise moderatorilor (suspendare temporară pe chat)
MOD_MUTE_DURATIONS = {"5m", "10m", "15m"}


def mute_remaining(user: dict):
    """Return (is_muted, until_iso_or_None). Permanent uses year 9999 sentinel.
    Robust față de valori legacy (date naive fără fus orar, timestamp, format PHP) — nu aruncă niciodată."""
    mu = user.get("muted_until")
    if not mu:
        return False, None
    try:
        until = datetime.fromisoformat(mu) if isinstance(mu, str) else mu
        if not isinstance(until, datetime):
            return False, None
        if until.tzinfo is None:
            until = until.replace(tzinfo=timezone.utc)
        if until <= datetime.now(timezone.utc):
            return False, None
    except Exception:
        return False, None
    return True, mu


def user_is_muted(user: dict) -> bool:
    is_muted, _ = mute_remaining(user)
    return is_muted


async def find_user_by_id(uid: str):
    if not uid:
        return None
    u = await db.users.find_one({"id": uid})
    if u:
        return u
    try:
        return await db.users.find_one({"_id": ObjectId(uid)})
    except Exception:
        return None


def serialize_user(doc: dict) -> dict:
    return {
        "id": uid_of(doc),
        "email": doc["email"],
        "name": user_name(doc),
        "avatar": user_avatar(doc),
        "role": doc.get("role", "user"),
        "plus": user_is_plus(doc),
        "points": int(doc.get("points", 0)),
        "email_verified": doc.get("email_verified", True),
        "banned": doc.get("banned", False),
        "muted_until": doc.get("muted_until"),
        "spins": int(doc.get("spins", 0)),
        "last_ip": doc.get("last_ip", ""),
        "total_time_seconds": doc.get("presence_seconds", doc.get("total_time_seconds", 0)),
        "last_seen": doc.get("last_active") or doc.get("last_seen"),
        "created_at": doc.get("created_at"),
        "chat_style": doc.get("chat_style") or default_chat_style(),
        "nickname_updated_at": doc.get("nickname_updated_at"),
        "event_avatars": doc.get("event_avatars", []),
        "avatar_frame": doc.get("avatar_frame"),
        "frames_unlocked": doc.get("frames_unlocked", []),
        "xmas_letters": int(doc.get("xmas_letters", 0) or 0),
        "hide_widgets": bool(doc.get("hide_widgets", False)) if user_is_plus(doc) else False,
        "status": doc.get("status", "active"),
        "rejection_reason": doc.get("rejection_reason"),
    }


# ---------- chat style (PLUS only cosmetic) ----------
ALLOWED_FONTS = {"default", "serif", "mono", "cursive", "display", "handwritten"}
ALLOWED_NAME_FONTS = {"default", "jellybean", "headbang"}
ALLOWED_GLOWS = {"none", "gold", "cyan", "pink", "green", "red", "purple", "white"}
ALLOWED_GRADIENTS = {"none", "gold", "sunset", "ocean", "candy", "neon", "aurora", "fire"}
ALLOWED_BUBBLES = {"none", "capybara", "ice", "planet", "neon", "retro", "gold", "holo", "bubblegum", "halloween"}
ALLOWED_NAME_COLORS = {"default", "gold", "orange", "red", "pink", "purple", "blue", "cyan", "green"}


def default_chat_style() -> dict:
    return {
        "font": "default",
        "name_font": "default",
        "glow": "none",
        "bold": False,
        "italic": False,
        "sparkle": False,
        "shadow": False,
        "gradient": "none",
        "bubble": "none",
        "name_color": "default",
    }


def sanitize_chat_style(style: Optional[dict]) -> dict:
    base = default_chat_style()
    if not isinstance(style, dict):
        return base
    font = style.get("font")
    name_font = style.get("name_font")
    glow = style.get("glow")
    grad = style.get("gradient")
    bubble = style.get("bubble")
    name_color = style.get("name_color")
    return {
        "font": font if font in ALLOWED_FONTS else "default",
        "name_font": name_font if name_font in ALLOWED_NAME_FONTS else "default",
        "glow": glow if glow in ALLOWED_GLOWS else "none",
        "gradient": grad if grad in ALLOWED_GRADIENTS else "none",
        "bubble": bubble if bubble in ALLOWED_BUBBLES else "none",
        "name_color": name_color if name_color in ALLOWED_NAME_COLORS else "default",
        "bold": bool(style.get("bold", False)),
        "italic": bool(style.get("italic", False)),
        "sparkle": bool(style.get("sparkle", False)),
        "shadow": bool(style.get("shadow", False)),
    }


# Premium avatars (Cartoonix PLUS only)
PREMIUM_AVATARS = {
    "/avatars/plus-goku-bg.gif",
    "/avatars/plus-scarecrow-bg.gif",
    "/avatars/plus-cat-bg.gif",
    "/avatars/plus-mickey-bg.gif",
    "/avatars/plus-pig-bg.gif",
    "/avatars/plus-skeleton-v2.gif",
    "/avatars/plus-graveyard-bg.gif",
    "/avatars/plus-skeleton-yoga-bg.gif",
}

# Avatars that must be unlocked (bought / earned) before a user can equip them.
LIMITED_AVATARS = {
    "/halloween/avatar-scarecrow.gif",
    "/xmas/avatar-snowman.svg",
    "/xmas/avatar-squirtle.svg",
    "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/607eee3eb931246d_Magical%20Santa%20Avatar%20with%20Golden%20Sparkles.png",
}

# Avatar frames (decorative overlay on top of the avatar circle). Free for all users.
AVATAR_FRAMES = {
    "/frames/witch-hat.png",
    "/frames/pumpkin-ring.png",
    "/frames/fire-ring.png",
    "/frames/dragon-ring.png",
    "/frames/zombie-hands.png",
    "/frames/witch-moon.png",
    "/frames/robin-wreath.png",
    "/frames/autumn-cat.png",
    "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/9cace94f7bcc0595_animated.png",
    "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/2388f12772a3abc0_animated.png",
    "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/bbb577b34d856dca_animated.png",
    "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/1805bf3da20fdbe0_animated.png",
    "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/a7345c7f3c36ed9f_animated.png",
    "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/356e18061d77dc96_animated.png",
}

# Frames that must be unlocked (won at /spin or bought in /lobby/rewards) before equipping.
LOCKED_AVATAR_FRAMES = {
    "/frames/witch-hat.png",
    "/frames/pumpkin-ring.png",
    "/frames/zombie-hands.png",
    "/frames/witch-moon.png",
    "/frames/robin-wreath.png",
    "/frames/autumn-cat.png",
    "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/9cace94f7bcc0595_animated.png",
    "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/2388f12772a3abc0_animated.png",
    "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/bbb577b34d856dca_animated.png",
    "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/1805bf3da20fdbe0_animated.png",
    "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/a7345c7f3c36ed9f_animated.png",
    "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/356e18061d77dc96_animated.png",
}


def get_client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else ""


async def get_current_user(creds: Optional[HTTPAuthorizationCredentials] = Depends(security)) -> dict:
    if creds is None:
        raise HTTPException(status_code=401, detail="Nu ești autentificat")
    token = creds.credentials
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        if payload.get("type", "access") != "access":
            raise HTTPException(status_code=401, detail="Token invalid")
        user = await find_user_by_id(payload["sub"])
        if not user:
            raise HTTPException(status_code=401, detail="Utilizator inexistent")
        if user.get("banned"):
            raise HTTPException(status_code=403, detail="Cont suspendat")
        return user
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Sesiune expirată")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Token invalid")


async def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Acces interzis")
    return user


async def resolve_oidc_app_user(authorization: Optional[str]) -> dict:
    """Bearer app token (normal session or oidc_login) -> user, for the OIDC consent approval."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Nu ești autentificat")
    try:
        payload = jwt.decode(authorization[7:].strip(), JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Sesiune expirată")
    if payload.get("type", "access") not in ("access", "oidc_login"):
        raise HTTPException(status_code=401, detail="Token invalid")
    user = await find_user_by_id(payload.get("sub", ""))
    if not user:
        raise HTTPException(status_code=401, detail="Utilizator inexistent")
    return user


# Roluri permise în platformă. "founder" = Hall of Fame (badge FONDATOR).
ALLOWED_ROLES = {"user", "moderator", "admin", "founder"}
# Roluri de "staff" care nu pot fi moderate pe chat.
STAFF_ROLES = {"admin", "moderator", "founder"}


async def require_moderator(user: dict = Depends(get_current_user)) -> dict:
    """Permite acces moderatorilor ȘI administratorilor."""
    if user.get("role") not in ("admin", "moderator"):
        raise HTTPException(status_code=403, detail="Acces interzis")
    return user


# ---------- models ----------
class RegisterInput(BaseModel):
    name: str
    email: EmailStr
    password: str = Field(min_length=6)
    avatar: Optional[str] = ""


class RegisterStartInput(BaseModel):
    name: str
    email: EmailStr
    password: str = Field(min_length=6)
    avatar: Optional[str] = ""


class RegisterVerifyInput(BaseModel):
    email: EmailStr
    code: str


class LoginInput(BaseModel):
    email: EmailStr
    password: str
    purpose: Optional[str] = None


class AvatarInput(BaseModel):
    avatar: str


class AvatarFrameInput(BaseModel):
    frame: Optional[str] = None


class HideWidgetsInput(BaseModel):
    hide_widgets: bool


class ProfileInput(BaseModel):
    name: str


class Episode(BaseModel):
    number: int
    title: str
    video_url: str
    duration: Optional[str] = ""
    season: Optional[str] = None


class ShowInput(BaseModel):
    title: str
    description: str
    thumbnail: str
    banner: Optional[str] = ""
    category: str
    channel: str
    year: Optional[str] = ""
    genres: List[str] = []
    vps_path: Optional[str] = ""
    audio_lang: Optional[str] = "ro"
    episodes: List[Episode] = []


def serialize_show(doc: dict) -> dict:
    doc = dict(doc)
    doc["id"] = str(doc.pop("_id"))
    doc["audio_lang"] = doc.get("audio_lang") or "ro"
    return doc


# ---------- OTP / Brevo email helpers ----------
def _otp_hash(code: str) -> str:
    return hmac.new(JWT_SECRET.encode(), code.encode(), hashlib.sha256).hexdigest()


def _make_otp() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


async def send_otp_email(to_email: str, name: str, code: str):
    if not BREVO_API_KEY or not BREVO_SENDER_EMAIL:
        raise RuntimeError("Brevo nu este configurat")
    display_name = (name or "").strip() or "acolo"
    html = f"""
    <div style="font-family:Arial,Helvetica,sans-serif;background:#0a0a0a;padding:32px;color:#ffffff;">
      <div style="max-width:480px;margin:0 auto;background:#141414;border:1px solid rgba(255,255,255,0.08);border-radius:16px;padding:32px;">
        <h1 style="color:#ffcc00;margin:0 0 8px;font-size:24px;">Cartoonix</h1>
        <p style="color:#cccccc;margin:0 0 24px;">Salut, {display_name}! Codul tău de verificare este:</p>
        <div style="font-size:36px;font-weight:800;letter-spacing:10px;color:#ffffff;background:#0a0a0a;border:1px solid rgba(255,204,0,0.4);border-radius:12px;padding:18px;text-align:center;">
          {code}
        </div>
        <p style="color:#888888;margin:24px 0 0;font-size:13px;">Codul expiră în {OTP_TTL_MINUTES} minute. Dacă nu ai cerut acest cod, ignoră acest email.</p>
      </div>
    </div>
    """
    payload = {
        "sender": {"name": BREVO_SENDER_NAME, "email": BREVO_SENDER_EMAIL},
        "to": [{"email": to_email}],
        "subject": "Codul tău de verificare Cartoonix",
        "htmlContent": html,
    }
    headers = {
        "api-key": BREVO_API_KEY,
        "accept": "application/json",
        "content-type": "application/json",
    }
    async with httpx.AsyncClient(timeout=20) as http_client:
        r = await http_client.post("https://api.brevo.com/v3/smtp/email", json=payload, headers=headers)
        r.raise_for_status()


async def send_reset_email(to_email: str, name: str, link: str):
    if not BREVO_API_KEY or not BREVO_SENDER_EMAIL:
        raise RuntimeError("Brevo nu este configurat")
    display_name = (name or "").strip() or "acolo"
    html = f"""
    <div style="font-family:Arial,Helvetica,sans-serif;background:#0a0a0a;padding:32px;color:#ffffff;">
      <div style="max-width:480px;margin:0 auto;background:#141414;border:1px solid rgba(255,255,255,0.08);border-radius:16px;padding:32px;">
        <h1 style="color:#ffcc00;margin:0 0 8px;font-size:24px;">Cartoonix</h1>
        <p style="color:#cccccc;margin:0 0 24px;">Salut, {display_name}! Ai cerut resetarea parolei pentru contul tău Cartoonix. Apasă butonul de mai jos pentru a-ți seta o parolă nouă:</p>
        <div style="text-align:center;margin:0 0 24px;">
          <a href="{link}" style="display:inline-block;background:#ec1c24;color:#ffffff;text-decoration:none;font-weight:800;padding:14px 28px;border-radius:12px;font-size:16px;">Resetează parola</a>
        </div>
        <p style="color:#888888;margin:0 0 8px;font-size:13px;">Sau copiază acest link în browser:</p>
        <p style="color:#ffcc00;margin:0 0 24px;font-size:12px;word-break:break-all;">{link}</p>
        <p style="color:#888888;margin:0;font-size:13px;">Linkul expiră în {RESET_TTL_MINUTES} de minute. Dacă nu ai cerut resetarea parolei, ignoră acest email — parola ta rămâne neschimbată.</p>
      </div>
    </div>
    """
    payload = {
        "sender": {"name": BREVO_SENDER_NAME, "email": BREVO_SENDER_EMAIL},
        "to": [{"email": to_email}],
        "subject": "Resetare parolă Cartoonix",
        "htmlContent": html,
    }
    headers = {
        "api-key": BREVO_API_KEY,
        "accept": "application/json",
        "content-type": "application/json",
    }
    async with httpx.AsyncClient(timeout=20) as http_client:
        r = await http_client.post("https://api.brevo.com/v3/smtp/email", json=payload, headers=headers)
        r.raise_for_status()
@api_router.post("/auth/register/start")
async def register_start(data: RegisterStartInput, request: Request):
    email = data.email.lower()
    if await db.users.find_one({"email": email}):
        raise HTTPException(status_code=400, detail="Acest email este deja folosit")
    name_clean = (data.name or "").strip()
    if not name_clean:
        raise HTTPException(status_code=400, detail="Numele nu poate fi gol")
    if await db.users.find_one({"nickname": {"$regex": f"^{re.escape(name_clean)}$", "$options": "i"}}):
        raise HTTPException(status_code=400, detail="Acest nume de utilizator este deja folosit. Încearcă altul.")
    ip = get_client_ip(request)
    if await db.banned_ips.find_one({"ip": ip}):
        raise HTTPException(status_code=403, detail="Acces interzis")
    now = datetime.now(timezone.utc)
    existing = await db.otp_verifications.find_one({"email": email})
    if existing and existing.get("last_sent_at"):
        try:
            last = datetime.fromisoformat(existing["last_sent_at"])
            elapsed = (now - last).total_seconds()
            if elapsed < OTP_RESEND_COOLDOWN_SECONDS:
                wait = int(OTP_RESEND_COOLDOWN_SECONDS - elapsed)
                raise HTTPException(status_code=429, detail=f"Așteaptă {wait}s înainte de a cere un cod nou")
        except HTTPException:
            raise
        except Exception:
            pass
    code = _make_otp()
    expires_dt = now + timedelta(minutes=OTP_TTL_MINUTES)
    await db.otp_verifications.update_one(
        {"email": email},
        {"$set": {
            "email": email,
            "name": data.name,
            "avatar": data.avatar or "",
            "password_hash": hash_password(data.password),
            "otp_hash": _otp_hash(code),
            "expiresAt": expires_dt,          # BSON date -> used by TTL index
            "expires_iso": expires_dt.isoformat(),
            "last_sent_at": now.isoformat(),
            "attempts": 0,
            "created_at": now.isoformat(),
        }},
        upsert=True,
    )
    try:
        await send_otp_email(email, data.name, code)
    except httpx.HTTPStatusError as e:
        logger.error(f"Brevo error {e.response.status_code}: {e.response.text}")
        raise HTTPException(status_code=400, detail="Nu am putut trimite emailul de verificare. Verifică adresa și încearcă din nou.")
    except Exception as e:
        logger.error(f"Brevo send failed: {e}")
        raise HTTPException(status_code=400, detail="Nu am putut trimite emailul de verificare. Încearcă din nou.")
    return {"ok": True, "message": "Ți-am trimis un cod de verificare pe email", "email": email}


@api_router.post("/auth/register/verify")
async def register_verify(data: RegisterVerifyInput, request: Request):
    email = data.email.lower()
    record = await db.otp_verifications.find_one({"email": email})
    if not record:
        raise HTTPException(status_code=400, detail="Nu există o cerere de înregistrare pentru acest email. Reia procesul.")
    now = datetime.now(timezone.utc)
    try:
        expired = datetime.fromisoformat(record["expires_iso"]) <= now
    except Exception:
        expired = True
    if expired:
        await db.otp_verifications.delete_one({"email": email})
        raise HTTPException(status_code=400, detail="Codul a expirat. Cere unul nou.")
    if record.get("attempts", 0) >= OTP_MAX_ATTEMPTS:
        await db.otp_verifications.delete_one({"email": email})
        raise HTTPException(status_code=429, detail="Prea multe încercări greșite. Reia procesul de înregistrare.")
    if not hmac.compare_digest(record.get("otp_hash", ""), _otp_hash(data.code.strip())):
        await db.otp_verifications.update_one({"email": email}, {"$inc": {"attempts": 1}})
        raise HTTPException(status_code=400, detail="Cod incorect")
    try:
        if await db.users.find_one({"email": email}):
            await db.otp_verifications.delete_one({"email": email})
            raise HTTPException(status_code=400, detail="Acest email este deja folosit")
        name_clean = (record.get("name") or "").strip()
        if await db.users.find_one({"nickname": {"$regex": f"^{re.escape(name_clean)}$", "$options": "i"}}):
            await db.otp_verifications.delete_one({"email": email})
            raise HTTPException(status_code=400, detail="Acest nume de utilizator este deja folosit. Încearcă altul.")
        ip = get_client_ip(request)
        now_iso = datetime.now(timezone.utc).isoformat()
        new_id = str(uuid.uuid4())
        approval = await db.settings.find_one({"key": "account_approval"})
        needs_approval = bool(approval and approval.get("enabled"))
        doc = {
            "id": new_id,
            "email": email,
            "password_hash": record["password_hash"],
            "nickname": record.get("name", ""),
            "avatar_url": record.get("avatar", ""),
            "role": "user",
            "subscription": "free",
            "email_verified": True,
            "banned": False,
            "spins": 1,
            "last_ip": ip,
            "status": "pending" if needs_approval else "active",
            "accepted_terms_at": now_iso,
            "created_at": now_iso,
            "last_active": now_iso,
        }
        res = await db.users.insert_one(doc)
        doc["_id"] = res.inserted_id
        await db.otp_verifications.delete_one({"email": email})
        token = create_access_token(new_id, email)
        return {"token": token, "user": serialize_user(doc), "pending": needs_approval}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"register_verify failed for {email}: {e}")
        raise HTTPException(status_code=400, detail="Nu am putut finaliza înregistrarea. Încearcă din nou în câteva momente.")


class AdminCreateUserInput(BaseModel):
    email: EmailStr
    password: str = Field(min_length=6)
    name: str
    plus: bool = False


@api_router.post("/admin/users")
async def admin_create_user(data: AdminCreateUserInput, admin: dict = Depends(require_admin)):
    email = data.email.lower()
    if await db.users.find_one({"email": email}):
        raise HTTPException(status_code=400, detail="Acest email este deja folosit")
    now_iso = datetime.now(timezone.utc).isoformat()
    new_id = str(uuid.uuid4())
    doc = {
        "id": new_id,
        "email": email,
        "password_hash": hash_password(data.password),
        "nickname": data.name,
        "avatar_url": "",
        "role": "user",
        "subscription": "plus" if data.plus else "free",
        "email_verified": True,
        "banned": False,
        "spins": 1,
        "accepted_terms_at": now_iso,
        "created_at": now_iso,
        "last_active": now_iso,
        "created_by_admin": uid_of(admin),
    }
    if data.plus:
        doc["plus_since"] = now_iso
    res = await db.users.insert_one(doc)
    doc["_id"] = res.inserted_id
    return {"ok": True, "user": serialize_user(doc)}


@api_router.post("/auth/login")
async def login(data: LoginInput, request: Request):
    email = data.email.lower()
    ip = get_client_ip(request)
    if await db.banned_ips.find_one({"ip": ip}):
        raise HTTPException(status_code=403, detail="Acces interzis de pe această adresă IP")
    user = await db.users.find_one({"email": email})
    if not user or not verify_password(data.password, get_stored_hash(user)):
        raise HTTPException(status_code=401, detail="Email sau parolă incorectă")
    if user.get("banned"):
        raise HTTPException(status_code=403, detail="Cont suspendat")
    status = user.get("status", "active")
    if status == "pending":
        raise HTTPException(status_code=403, detail="Contul tău este în așteptarea aprobării unui administrator. Vei putea intra după ce contul este aprobat.")
    if status == "rejected":
        reason = user.get("rejection_reason") or "Nespecificat"
        raise HTTPException(status_code=403, detail=f"Contul tău a fost respins. Motiv: {reason}")
    settings = await db.settings.find_one({"key": "maintenance"})
    vision = await db.settings.find_one({"key": "vision_page"})
    site_closed = bool((settings and settings.get("enabled")) or (vision and vision.get("enabled")))
    if site_closed and data.purpose == "oidc" and user.get("role") != "admin":
        # Cartoonix Land works independently of the site being closed: issue a consent-only token.
        return {"oidc_token": create_oidc_login_token(uid_of(user)), "name": user_name(user)}
    if settings and settings.get("enabled") and user.get("role") != "admin":
        raise HTTPException(status_code=503, detail="Platforma este momentan în mentenanță. Revenim curând!")
    if vision and vision.get("enabled") and user.get("role") != "admin":
        raise HTTPException(status_code=503, detail="Cartoonix pregătește o nouă etapă. Momentan conectarea este dezactivată.")
    now_iso = datetime.now(timezone.utc).isoformat()
    await db.users.update_one({"_id": user["_id"]}, {"$set": {"last_ip": ip, "last_login": now_iso, "last_active": now_iso}})
    user["last_ip"] = ip
    token = create_access_token(uid_of(user), email)
    try:
        ctx = current_request_context()
        await db.auth_audit_log.insert_one({
            "id": "auth_" + uuid.uuid4().hex, "user_id": uid_of(user), "email": user.get("email"), "event": "login_password",
            "at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
            "ip": ctx.get("ip"), "ip_source": ctx.get("ip_source"), "ip_country": ctx.get("ip_country"),
            "user_agent": ctx.get("user_agent"),
            "session_audit_id": "sess_" + hashlib.sha256(token.encode()).hexdigest()[:24],  # fingerprint only, never the token
            "expires_at": datetime.now(timezone.utc) + timedelta(days=730),
        })
    except Exception as e:
        logger.error(f"auth audit failed: {e}")
    return {"token": token, "user": serialize_user(user)}


@api_router.get("/auth/me")
async def me(user: dict = Depends(get_current_user)):
    return serialize_user(user)


@api_router.get("/users/{user_id}/profile")
async def get_public_profile(user_id: str, current_user: dict = Depends(get_current_user)):
    target = await find_user_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Utilizator inexistent")
    uid = uid_of(target)
    msg_count = await db.chat_messages.count_documents({"user_id": uid})
    online_threshold = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
    last_active = target.get("last_active") or target.get("last_seen")
    leaderboard_rank = None
    if str(target.get("role", "user")).lower() != "admin":
        my_secs = target.get("presence_seconds", target.get("total_time_seconds", 0)) or 0
        leaderboard_rank = await db.users.count_documents({
            "role": {"$ne": "admin"}, "presence_seconds": {"$gt": my_secs},
        }) + 1
    return {
        "id": uid,
        "name": user_name(target),
        "avatar": user_avatar(target),
        "avatar_frame": target.get("avatar_frame"),
        "plus": user_is_plus(target),
        "donor": user_is_donor(target),
        "role": target.get("role", "user"),
        "created_at": target.get("created_at"),
        "total_time_seconds": target.get("presence_seconds", target.get("total_time_seconds", 0)),
        "chat_msg_count": msg_count,
        "event_avatars": target.get("event_avatars", []),
        "online": bool(last_active and str(last_active) >= online_threshold),
        "leaderboard_rank": leaderboard_rank,
    }


@api_router.put("/auth/avatar")
async def update_avatar(data: AvatarInput, user: dict = Depends(get_current_user)):
    if data.avatar in PREMIUM_AVATARS and not user_is_plus(user):
        raise HTTPException(status_code=403, detail="Acest avatar este disponibil doar pentru membrii Cartoonix PLUS")
    if data.avatar in LIMITED_AVATARS and data.avatar not in (user.get("event_avatars") or []):
        raise HTTPException(status_code=403, detail="Acest avatar trebuie deblocat mai întâi din magazin")
    await db.users.update_one({"_id": user["_id"]}, {"$set": {"avatar_url": data.avatar}})
    user["avatar_url"] = data.avatar
    return serialize_user(user)


@api_router.put("/auth/avatar-frame")
async def update_avatar_frame(data: AvatarFrameInput, user: dict = Depends(get_current_user)):
    frame = (data.frame or "").strip() or None
    if frame and frame not in AVATAR_FRAMES:
        raise HTTPException(status_code=400, detail="Ramă invalidă")
    if frame and frame in LOCKED_AVATAR_FRAMES and frame not in (user.get("frames_unlocked") or []):
        raise HTTPException(status_code=403, detail="Trebuie să deblochezi această ramă mai întâi (câștig-o la /spin sau cumpăr-o din magazin)")
    await db.users.update_one({"_id": user["_id"]}, {"$set": {"avatar_frame": frame}})
    user["avatar_frame"] = frame
    return serialize_user(user)


@api_router.put("/auth/hide-widgets")
async def update_hide_widgets(data: HideWidgetsInput, user: dict = Depends(get_current_user)):
    if not user_is_plus(user):
        raise HTTPException(status_code=403, detail="Această opțiune este disponibilă doar pentru membrii Cartoonix PLUS")
    await db.users.update_one({"_id": user["_id"]}, {"$set": {"hide_widgets": bool(data.hide_widgets)}})
    user["hide_widgets"] = bool(data.hide_widgets)
    return serialize_user(user)


@api_router.put("/auth/profile")
async def update_profile(data: ProfileInput, user: dict = Depends(get_current_user)):
    new_name = (data.name or "").strip()
    if not new_name:
        raise HTTPException(status_code=400, detail="Numele nu poate fi gol")
    current_name = user_name(user)
    # If unchanged, no-op (no cooldown enforced)
    if new_name != current_name:
        # Cooldown: allow rename only once every 30 days (admins bypass)
        last = user.get("nickname_updated_at")
        if last and user.get("role") != "admin":
            try:
                last_dt = datetime.fromisoformat(last)
            except Exception:
                last_dt = None
            if last_dt:
                next_dt = last_dt + timedelta(days=30)
                if datetime.now(timezone.utc) < next_dt:
                    remaining_days = max(1, (next_dt - datetime.now(timezone.utc)).days)
                    raise HTTPException(
                        status_code=400,
                        detail=f"Numele poate fi schimbat o dată la 30 de zile. Reîncearcă în {remaining_days} zile.",
                    )
        await db.users.update_one(
            {"_id": user["_id"]},
            {"$set": {"nickname": new_name, "nickname_updated_at": datetime.now(timezone.utc).isoformat()}},
        )
        user["nickname"] = new_name
        user["nickname_updated_at"] = datetime.now(timezone.utc).isoformat()
    return serialize_user(user)


class ChangePasswordInput(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=6, max_length=200)


@api_router.put("/auth/password")
async def change_password(data: ChangePasswordInput, user: dict = Depends(get_current_user)):
    if not verify_password(data.current_password, user["password_hash"]):
        raise HTTPException(status_code=400, detail="Parola actuală este incorectă")
    if data.current_password == data.new_password:
        raise HTTPException(status_code=400, detail="Noua parolă trebuie să fie diferită de cea actuală")
    await db.users.update_one(
        {"_id": user["_id"]},
        {"$set": {"password_hash": hash_password(data.new_password)}},
    )
    return {"ok": True}


# ---------- password reset (forgot password) ----------
class ForgotPasswordInput(BaseModel):
    email: str = Field(min_length=3, max_length=200)


class ResetPasswordInput(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    new_password: str = Field(min_length=6, max_length=200)


def _hash_reset_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@api_router.post("/auth/forgot-password")
async def forgot_password(data: ForgotPasswordInput, request: Request):
    email = data.email.strip().lower()
    generic = {"ok": True, "message": "Dacă există un cont cu acest email, vei primi un link de resetare."}
    user = await db.users.find_one({"email": email})
    if not user:
        return generic  # anti-enumeration: don't reveal whether the email exists
    now = datetime.now(timezone.utc)
    token = secrets.token_urlsafe(32)
    await db.password_reset_tokens.delete_many({"user_id": uid_of(user)})
    await db.password_reset_tokens.insert_one({
        "user_id": uid_of(user),
        "email": email,
        "token_hash": _hash_reset_token(token),
        "expires_at": (now + timedelta(minutes=RESET_TTL_MINUTES)).isoformat(),
        "used": False,
        "created_at": now.isoformat(),
    })
    origin = (request.headers.get("origin") or "").rstrip("/")
    if not origin:
        ref = request.headers.get("referer") or ""
        if ref:
            from urllib.parse import urlparse
            p = urlparse(ref)
            origin = f"{p.scheme}://{p.netloc}"
    base = origin or os.environ.get("PUBLIC_APP_URL", "https://cartoonix.ro").rstrip("/")
    link = f"{base}/reset-password?token={token}"
    try:
        await send_reset_email(email, user_name(user), link)
    except Exception as e:
        logging.getLogger(__name__).error(f"Reset email failed: {e}")
    return generic


@api_router.post("/auth/reset-password")
async def reset_password(data: ResetPasswordInput):
    record = await db.password_reset_tokens.find_one({"token_hash": _hash_reset_token(data.token)})
    if not record or record.get("used"):
        raise HTTPException(status_code=400, detail="Link invalid sau deja folosit. Cere unul nou.")
    try:
        expires = datetime.fromisoformat(record["expires_at"])
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
    except Exception:
        expires = datetime.now(timezone.utc) - timedelta(seconds=1)
    if datetime.now(timezone.utc) > expires:
        raise HTTPException(status_code=400, detail="Linkul de resetare a expirat. Cere unul nou.")
    user = await db.users.find_one({"email": record["email"]})
    if not user:
        raise HTTPException(status_code=400, detail="Contul nu a fost găsit.")
    await db.users.update_one({"_id": user["_id"]}, {"$set": {"password_hash": hash_password(data.new_password)}})
    await db.password_reset_tokens.update_one({"_id": record["_id"]}, {"$set": {"used": True, "used_at": datetime.now(timezone.utc).isoformat()}})
    return {"ok": True, "message": "Parola a fost schimbată. Te poți conecta acum."}


class ChatStyleInput(BaseModel):
    font: Optional[str] = None
    name_font: Optional[str] = None
    glow: Optional[str] = None
    gradient: Optional[str] = None
    bubble: Optional[str] = None
    name_color: Optional[str] = None
    bold: Optional[bool] = False
    italic: Optional[bool] = False
    sparkle: Optional[bool] = False
    shadow: Optional[bool] = False


@api_router.put("/auth/chat-style")
async def update_chat_style(data: ChatStyleInput, user: dict = Depends(get_current_user)):
    if not user_is_plus(user):
        raise HTTPException(status_code=403, detail="Stilul de chat personalizat este disponibil doar pentru membrii Cartoonix PLUS")
    style = sanitize_chat_style(data.model_dump())
    await db.users.update_one({"_id": user["_id"]}, {"$set": {"chat_style": style}})
    user["chat_style"] = style
    return serialize_user(user)


@api_router.post("/auth/subscribe")
async def subscribe(user: dict = Depends(get_current_user)):
    # Admin-only manual grant kept as fallback (nu se folosește în flow-ul de plată real)
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Folosește pagina de plată pentru a activa PLUS")
    await db.users.update_one({"_id": user["_id"]}, {"$set": {"subscription": "plus"}})
    user["subscription"] = "plus"
    return serialize_user(user)


# ---------- Stripe payments (Cartoonix PLUS - plată unică lifetime) ----------
class CheckoutRequest(BaseModel):
    origin_url: str


def _get_stripe_checkout(request: Request) -> StripeCheckout:
    host_url = str(request.base_url)
    webhook_url = f"{host_url}api/webhook/stripe"
    return StripeCheckout(api_key=STRIPE_API_KEY, webhook_url=webhook_url)


def _stripe_configure():
    """Setează cheia și endpoint-ul Stripe. Cheia de test Emergent rutează prin proxy;
    cheia reală (sk_live/sk_test real) merge direct la api.stripe.com."""
    stripe.api_key = STRIPE_API_KEY
    if "sk_test_emergent" in STRIPE_API_KEY:
        stripe.api_base = "https://integrations.emergentagent.com/stripe"
    else:
        stripe.api_base = "https://api.stripe.com"


def _sobj_get(o, key, default=None):
    if o is None:
        return default
    if isinstance(o, dict):
        return o.get(key, default)
    return getattr(o, key, default) if not hasattr(o, "get") else o.get(key, default)


def _sobj_id(o):
    if o is None:
        return None
    if isinstance(o, str):
        return o
    return _sobj_get(o, "id")


def _epoch_iso(ts) -> Optional[str]:
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).isoformat()
    except Exception:
        return None


def stripe_mode() -> str:
    return "live" if STRIPE_API_KEY.startswith(("sk_live", "rk_live")) else "test"


def stripe_dashboard_url(pi: Optional[str] = None, session_id: Optional[str] = None) -> Optional[str]:
    base = "https://dashboard.stripe.com" + ("" if stripe_mode() == "live" else "/test")
    if pi:
        return f"{base}/payments/{pi}"
    if session_id:
        return f"{base}/checkout/sessions/{session_id}"
    return None


async def _stripe_verify_session(session_id: str) -> Optional[dict]:
    """SERVER-SIDE verification: fetch the Checkout Session straight from Stripe (never trust a
    webhook payload or the browser). Returns verified payment facts, or None if not paid."""
    from starlette.concurrency import run_in_threadpool
    _stripe_configure()
    session = None
    try:
        session = await run_in_threadpool(
            stripe.checkout.Session.retrieve, session_id, expand=["payment_intent", "payment_intent.latest_charge"])
    except Exception as e:
        logger.warning(f"[stripe-verify] expanded retrieve failed for {session_id}: {e}; retrying plain")
        session = await run_in_threadpool(stripe.checkout.Session.retrieve, session_id)
    s_status = _sobj_get(session, "status")
    p_status = _sobj_get(session, "payment_status")
    if not (s_status == "complete" or p_status in ("paid", "no_payment_required")):
        return None
    pi = _sobj_get(session, "payment_intent")
    charge = _sobj_get(pi, "latest_charge") if pi is not None and not isinstance(pi, str) else None
    if isinstance(pi, str):  # not expanded -> try to fetch the PaymentIntent for the charge id
        try:
            pi_obj = await run_in_threadpool(stripe.PaymentIntent.retrieve, pi)
            charge = _sobj_get(pi_obj, "latest_charge")
            pi = pi_obj
        except Exception as e:
            logger.warning(f"[stripe-verify] PaymentIntent retrieve failed: {e}")
    charge_obj = charge if (charge is not None and not isinstance(charge, str)) else None
    md = _sobj_get(session, "metadata") or {}
    return {
        "session_id": session_id,
        "payment_intent_id": _sobj_id(pi),
        "charge_id": _sobj_id(charge),
        "customer_id": _sobj_id(_sobj_get(session, "customer")),
        "amount_total": _sobj_get(session, "amount_total"),
        "currency": (_sobj_get(session, "currency") or "").lower() or None,
        "session_status": s_status,
        "payment_status": p_status,
        "metadata_user_id": _sobj_get(md, "user_id"),
        "metadata_product": _sobj_get(md, "product"),
        "livemode": bool(_sobj_get(session, "livemode")),
        "payment_confirmed_at": _epoch_iso(_sobj_get(charge_obj, "created")) if charge_obj else
                                _epoch_iso(_sobj_get(pi, "created")) if pi is not None and not isinstance(pi, str) else None,
        "charge_status": _sobj_get(charge_obj, "status") if charge_obj else None,
        # safe card summary only (never full PAN / CVV)
        "card_brand": _sobj_get(_sobj_get(_sobj_get(charge_obj, "payment_method_details"), "card"), "brand") if charge_obj else None,
        "card_last4": _sobj_get(_sobj_get(_sobj_get(charge_obj, "payment_method_details"), "card"), "last4") if charge_obj else None,
        "card_country": _sobj_get(_sobj_get(_sobj_get(charge_obj, "payment_method_details"), "card"), "country") if charge_obj else None,
        "receipt_url": _sobj_get(charge_obj, "receipt_url") if charge_obj else None,
    }


async def _audit_safe(**kw):
    try:
        return await audit_log(db, **kw)
    except Exception as e:  # audit must never break the business flow
        logger.error(f"[audit] write failed: {e} ({kw.get('source')}/{kw.get('action')})")
        return None


async def _inc_balance(user: dict, field: str, delta: int, *, source: str, product: Optional[str] = None,
                       quantity: int = 1, purchase_id: Optional[str] = None, details: Optional[dict] = None) -> Optional[int]:
    """Atomic credit of NIX ('points') or Mystery Box keys ('spins') + immutable audit record."""
    from pymongo import ReturnDocument
    upd = await db.users.find_one_and_update({"_id": user["_id"]}, {"$inc": {field: int(delta)}},
                                             return_document=ReturnDocument.AFTER)
    after = int((upd or {}).get(field, 0) or 0)
    await _audit_safe(user=upd or user, action="credit" if field == "points" else "key_credit",
                      asset="NIX" if field == "points" else "KEY", delta=int(delta), balance_after=after,
                      source=source, product=product, quantity=quantity, purchase_id=purchase_id, details=details)
    return after


async def _fulfill_session(session_id: str, *, event_id: Optional[str] = None, verified_via: str = "payment_status_poll"):
    """Idempotent: marchează tranzacția plătită și acordă beneficiul (PLUS sau puncte)
    exact o singură dată (garda pe modified_count previne dubla creditare).
    Creditarea are loc DOAR după verificarea server-side a sesiunii direct la Stripe."""
    record = await db.payment_transactions.find_one({"session_id": session_id})
    if not record or record.get("payment_status") == "paid":
        return
    try:
        facts = await _stripe_verify_session(session_id)
    except Exception as e:
        logger.error(f"[fulfill] Stripe verification failed for {session_id}: {e} — NOT crediting")
        return
    if not facts:
        logger.info(f"[fulfill] {session_id} not paid according to Stripe — NOT crediting")
        return
    product = record.get("product")
    if facts.get("metadata_user_id") and record.get("user_id") and facts["metadata_user_id"] != record["user_id"]:
        logger.error(f"[fulfill] user mismatch for {session_id} — NOT crediting")
        return
    if product == "cartoonix_donation" and facts.get("amount_total") is not None and \
            int(facts["amount_total"]) != int(round(float(record.get("amount") or 0) * 100)):
        logger.error(f"[fulfill] amount mismatch for {session_id} ({facts['amount_total']}) — NOT crediting")
        return
    now_iso = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    stripe_fields = {
        "stripe_payment_intent_id": facts.get("payment_intent_id"),
        "stripe_charge_id": facts.get("charge_id"),
        "stripe_customer_id": facts.get("customer_id"),
        "stripe_event_id": event_id,
        "stripe_livemode": facts.get("livemode"),
        "stripe_amount_total": facts.get("amount_total"),
        "stripe_currency": facts.get("currency"),
        "stripe_payment_status": facts.get("payment_status"),
        "stripe_charge_status": facts.get("charge_status"),
        "stripe_card": {"brand": facts.get("card_brand"), "last4": facts.get("card_last4"), "country": facts.get("card_country")},
        "stripe_receipt_url": facts.get("receipt_url"),
        "payment_confirmed_at": facts.get("payment_confirmed_at") or now_iso,
        "verified_at": now_iso,
        "verified_via": verified_via,
    }
    res = await db.payment_transactions.update_one(
        {"session_id": session_id, "payment_status": {"$ne": "paid"}},
        {"$set": {"status": "completed", "payment_status": "paid", "updated_at": now_iso, **stripe_fields}},
    )
    if res.modified_count == 0:
        return  # altă cale (webhook/poll) a onorat deja tranzacția
    try:
        await _assign_invoice_number(record["_id"])
    except Exception as e:
        logger.error(f"invoice number assign failed for {session_id}: {e}")
    user_id = record.get("user_id")
    if not user_id:
        return
    try:
        target = await find_user_by_id(user_id)
        if not target:
            return
        if product == "cartoonix_donation":
            pts = int(record.get("points", 0))
            if pts > 0:
                from pymongo import ReturnDocument
                upd = await db.users.find_one_and_update({"_id": target["_id"]}, {"$inc": {"points": pts}},
                                                         return_document=ReturnDocument.AFTER)
                after = int((upd or {}).get("points", 0) or 0)
                credited_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
                stripe_ids = {"payment_intent_id": facts.get("payment_intent_id"), "charge_id": facts.get("charge_id"),
                              "checkout_session_id": session_id, "customer_id": facts.get("customer_id"),
                              "event_id": event_id, "livemode": facts.get("livemode")}
                await db.points_ledger.insert_one({
                    "user_id": user_id,
                    "type": "donation",
                    "points": pts,
                    "amount": record.get("amount"),
                    "currency": record.get("currency"),
                    "session_id": session_id,
                    "balance_before": after - pts,
                    "balance_after": after,
                    "stripe_payment_intent_id": facts.get("payment_intent_id"),
                    "stripe_charge_id": facts.get("charge_id"),
                    "created_at": credited_at,
                })
                await db.payment_transactions.update_one({"session_id": session_id}, {"$set": {
                    "nix_credited": pts, "balance_before": after - pts, "balance_after": after, "credited_at": credited_at,
                    "username": user_name(target), "email": record.get("email") or target.get("email"),
                }})
                await _audit_safe(user=upd or target, action="credit", asset="NIX", delta=pts, balance_after=after,
                                  source="donation", product="NIX top-up (donation)", quantity=pts,
                                  purchase_id=session_id, stripe_ids=stripe_ids, occurred_at=credited_at,
                                  actor=f"system:{verified_via}",
                                  details={"amount_paid": record.get("amount"), "currency": (record.get("currency") or "").upper(),
                                           "payment_confirmed_at": stripe_fields["payment_confirmed_at"],
                                           "payment_status": facts.get("payment_status"),
                                           "base_points": record.get("base_points"), "bonus_percent": record.get("bonus_percent")})
        elif product == "xmas_charity":
            # Charity donation: no in-app benefit, just mark the pledge as paid.
            await db.xmas_donations.update_one(
                {"session_id": session_id},
                {"$set": {"status": "paid", "paid_at": datetime.now(timezone.utc).isoformat()}},
            )
        else:
            await db.users.update_one({"_id": target["_id"]}, {"$set": {"subscription": "plus"}})
    except Exception as e:
        logger.error(f"fulfill session failed: {e}")


# backwards-compatible alias
async def _grant_plus_for_session(session_id: str):
    await _fulfill_session(session_id)


@api_router.post("/payments/checkout")
async def create_checkout(body: CheckoutRequest, request: Request, user: dict = Depends(get_current_user)):
    if user_is_plus(user):
        raise HTTPException(status_code=400, detail="Ai deja Cartoonix PLUS activ")
    if not STRIPE_API_KEY:
        raise HTTPException(status_code=500, detail="Stripe nu este configurat")
    origin = body.origin_url.rstrip("/")
    success_url = f"{origin}/payment/success?session_id={{CHECKOUT_SESSION_ID}}"
    cancel_url = f"{origin}/payment/cancel"
    # Webhook URL kept in metadata so the emergentintegrations webhook parser still works.
    host_url = str(request.base_url)
    webhook_url = f"{host_url}api/webhook/stripe"
    stripe.api_key = STRIPE_API_KEY
    # Cheia de test Emergent rutează prin proxy-ul Emergent; cheia reală (pe live) merge direct.
    if "sk_test_emergent" in STRIPE_API_KEY:
        stripe.api_base = "https://integrations.emergentagent.com/stripe"
    else:
        stripe.api_base = "https://api.stripe.com"
    # Sumă definită SERVER-SIDE (niciodată din frontend). allow_promotion_codes activează
    # câmpul "Add promotion code" (codurile se creează în Stripe Dashboard).
    try:
        session = stripe.checkout.Session.create(
            mode="payment",
            payment_method_types=["card"],
            line_items=[{
                "price_data": {
                    "currency": PLUS_CURRENCY,
                    "product_data": {
                        "name": "Cartoonix PLUS — acces pe viață",
                        "description": "Deblochezi toate beneficiile PLUS pentru totdeauna. Plată unică.",
                    },
                    "unit_amount": int(round(PLUS_PRICE_RON * 100)),
                },
                "quantity": 1,
            }],
            allow_promotion_codes=True,
            custom_text={"submit": {"message": PLUS_CHECKOUT_MESSAGE}},
            customer_email=user.get("email") or None,
            success_url=success_url,
            cancel_url=cancel_url,
            metadata={"user_id": uid_of(user), "product": "cartoonix_plus_lifetime", "webhook_url": webhook_url},
        )
    except Exception as e:
        logger.error(f"stripe checkout create failed: {e}")
        raise HTTPException(status_code=500, detail="Nu s-a putut iniția plata. Încearcă din nou.")
    await db.payment_transactions.insert_one({
        "session_id": session.id,
        "user_id": uid_of(user),
        "email": user.get("email"),
        "product": "cartoonix_plus_lifetime",
        "amount": PLUS_PRICE_RON,
        "currency": PLUS_CURRENCY,
        "status": "initiated",
        "payment_status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    })
    return {"checkout_url": session.url, "session_id": session.id}


@api_router.get("/payments/status/{session_id}")
async def payment_status(session_id: str, request: Request):
    record = await db.payment_transactions.find_one({"session_id": session_id})
    if not record:
        raise HTTPException(status_code=404, detail="Tranzacție inexistentă")
    if record.get("payment_status") != "paid":
        try:
            from starlette.concurrency import run_in_threadpool
            _stripe_configure()
            session = await run_in_threadpool(stripe.checkout.Session.retrieve, session_id)
            s_status = getattr(session, "status", None)
            p_status = getattr(session, "payment_status", None)
            logger.info(f"[pay-poll] {session_id} status={s_status} payment_status={p_status}")
            # "complete" acoperă și comenzile gratuite (voucher 100% -> no_payment_required).
            if s_status == "complete" or p_status in ("paid", "no_payment_required"):
                await _fulfill_session(session_id, verified_via="payment_status_poll")
                record = await db.payment_transactions.find_one({"session_id": session_id})
        except Exception as e:
            logger.error(f"[pay-poll] status error for {session_id}: {e}")
    return {
        "session_id": record["session_id"],
        "status": record["status"],
        "payment_status": record["payment_status"],
        "product": record.get("product"),
        "points": int(record.get("points", 0)),
        "amount": record.get("amount"),
    }


# ---------- Invoices (facturi PLUS) ----------
SELLER_INFO = {
    "name": "PIXELVERSE SRL",
    "cui": "55447970",
    "reg_com": "J2026050461000",
    "county": "București",
    "city": "Sectorul 1",
    "address": "Bdul. Dinicu Golescu 7, Et. P, SP. COM. 3, Cod 010861",
}


INVOICE_PRODUCTS = {
    "cartoonix_plus_lifetime": {"type": "plus", "product": "Cartoonix PLUS — acces pe viață",
                                "description": "Abonament Cartoonix PLUS (plată unică, acces pe viață)"},
    "cartoonix_donation": {"type": "donation", "product": "Donație Cartoonix",
                           "description": "Donație pentru susținerea platformei Cartoonix"},
    "xmas_charity": {"type": "donation", "product": "Donație — Crăciun pentru Fiecare Familie",
                     "description": "Donație pentru pachete cu alimente pentru familiile nevoiașe"},
}


def _paid_date(t: dict) -> str:
    return t.get("updated_at") or t.get("created_at") or ""


async def _assign_invoice_number(txn_oid) -> Optional[str]:
    """Give a paid transaction a site-wide unique, sequential invoice number
    (CTX-<year>-<seq>, sequence restarts every year). Idempotent and race-safe:
    only the caller that wins the 'claim' step consumes a counter value, so no gaps."""
    t = await db.payment_transactions.find_one({"_id": txn_oid})
    if not t or t.get("payment_status") != "paid" or t.get("product") not in INVOICE_PRODUCTS:
        return None
    if t.get("invoice_number"):
        return t["invoice_number"]
    claim = await db.payment_transactions.update_one(
        {"_id": txn_oid, "invoice_number": {"$exists": False}, "invoice_claimed": {"$ne": True}},
        {"$set": {"invoice_claimed": True}},
    )
    if claim.modified_count == 0:
        t = await db.payment_transactions.find_one({"_id": txn_oid})
        return (t or {}).get("invoice_number")
    paid = _paid_date(t)
    year = paid[:4] if paid else str(datetime.now(timezone.utc).year)
    from pymongo import ReturnDocument
    ctr = await db.counters.find_one_and_update(
        {"_id": f"invoice_{year}"}, {"$inc": {"seq": 1}}, upsert=True, return_document=ReturnDocument.AFTER)
    number = f"CTX-{year}-{str(ctr['seq']).zfill(4)}"
    await db.payment_transactions.update_one({"_id": txn_oid}, {"$set": {"invoice_number": number}})
    return number


async def _renumber_invoices_once():
    """One-time migration: renumber ALL existing paid invoices site-wide in chronological order."""
    flag = await db.settings.update_one({"key": "invoice_numbering_global_v1"},
                                        {"$setOnInsert": {"key": "invoice_numbering_global_v1", "started_at": datetime.now(timezone.utc).isoformat()}},
                                        upsert=True)
    if flag.upserted_id is None:
        return
    await db.payment_transactions.update_many({}, {"$unset": {"invoice_number": "", "invoice_claimed": ""}})
    await db.counters.delete_many({"_id": {"$regex": "^invoice_"}})
    txns = await db.payment_transactions.find(
        {"payment_status": "paid", "product": {"$in": list(INVOICE_PRODUCTS.keys())}},
        {"_id": 1, "updated_at": 1, "created_at": 1}).to_list(100000)
    txns.sort(key=_paid_date)
    for t in txns:
        await _assign_invoice_number(t["_id"])
    logger.info(f"Invoice renumbering done: {len(txns)} invoices")


@api_router.get("/invoices")
async def list_invoices(user: dict = Depends(get_current_user)):
    txns = await db.payment_transactions.find({
        "user_id": uid_of(user),
        "product": {"$in": list(INVOICE_PRODUCTS.keys())},
        "payment_status": "paid",
    }).to_list(500)
    txns.sort(key=_paid_date)
    invoices = []
    for t in txns:
        created = _paid_date(t)
        number = t.get("invoice_number") or await _assign_invoice_number(t["_id"])
        sid = t.get("session_id", "")
        meta = INVOICE_PRODUCTS[t.get("product")]
        description = meta["description"]
        if t.get("product") == "cartoonix_donation" and t.get("points"):
            description += f" — {int(t.get('points'))} NIX primiți"
        invoices.append({
            "id": sid or str(t.get("_id")),
            "number": number,
            "date": created,
            "type": meta["type"],
            "product": meta["product"],
            "description": description,
            "amount": float(t.get("amount") or (PLUS_PRICE_RON if meta["type"] == "plus" else 0)),
            "currency": (t.get("currency") or PLUS_CURRENCY).upper(),
            "status": "Plătită",
        })
    invoices.reverse()  # newest first
    return {
        "seller": SELLER_INFO,
        "buyer": {
            "name": user_name(user),
            "email": user.get("email", ""),
        },
        "invoices": invoices,
    }


async def _verify_stripe_event(request: Request) -> tuple:
    """Returns (event_dict, verified_via). Signature check first; if that is not possible, the event
    is re-fetched from Stripe by id. The payload itself is never trusted for crediting: fulfilment
    always re-verifies the Checkout Session server-side."""
    from starlette.concurrency import run_in_threadpool
    payload = await request.body()
    secret = os.environ.get("STRIPE_WEBHOOK_SECRET")
    if secret:
        try:
            ev = stripe.Webhook.construct_event(payload, request.headers.get("stripe-signature", ""), secret)
            return ev.to_dict() if hasattr(ev, "to_dict") else dict(ev), "webhook_signature"
        except Exception as e:
            logger.warning(f"[webhook] signature check failed ({e}); trying Event.retrieve")
    try:
        raw = json.loads(payload.decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=400, detail="Webhook invalid")
    evt_id = raw.get("id")
    if not evt_id or not str(evt_id).startswith("evt_"):
        raise HTTPException(status_code=400, detail="Webhook invalid")
    try:
        _stripe_configure()
        ev = await run_in_threadpool(stripe.Event.retrieve, evt_id)
        return ev.to_dict() if hasattr(ev, "to_dict") else dict(ev), "event_retrieve"
    except stripe.InvalidRequestError:
        # Stripe says this event does not exist -> forged / foreign event: reject.
        logger.warning(f"[webhook] unknown event {evt_id} rejected")
        raise HTTPException(status_code=400, detail="Webhook invalid")
    except Exception as e:
        # e.g. proxy test key without Events API: keep the payload only as a HINT (session id);
        # crediting still requires the server-side Session verification in _fulfill_session.
        logger.warning(f"[webhook] Event.retrieve failed for {evt_id}: {e}")
        return raw, "payload_hint_session_reverified"


@api_router.post("/webhook/stripe")
@api_router.post("/stripe/webhook")
async def stripe_webhook(request: Request):
    from pymongo.errors import DuplicateKeyError
    event, verified_via = await _verify_stripe_event(request)
    evt_id = event.get("id")
    etype = event.get("type")
    obj = (event.get("data") or {}).get("object") or {}
    now = datetime.now(timezone.utc)
    try:
        await db.stripe_webhook_events.insert_one({
            "event_id": evt_id, "type": etype, "object_id": obj.get("id"), "received_at": now.isoformat(),
            "verified_via": verified_via, "status": "processing", "expires_at": now + timedelta(days=730)})
    except DuplicateKeyError:
        prev = await db.stripe_webhook_events.find_one({"event_id": evt_id})
        if prev and prev.get("status") == "processed":
            logger.info(f"[webhook] duplicate event {evt_id} ignored")
            return {"status": "ok", "duplicate": True}
    try:
        if etype in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
            sid = obj.get("id")
            logger.info(f"[webhook] {etype} sid={sid} via={verified_via}")
            if sid:
                await _fulfill_session(sid, event_id=evt_id if verified_via != "payload_hint_session_reverified" else None,
                                       verified_via=f"webhook:{verified_via}")
        elif etype in ("charge.refunded", "charge.dispute.created", "charge.dispute.closed") and verified_via != "payload_hint_session_reverified":
            pi = obj.get("payment_intent")
            field = "stripe_refund" if etype == "charge.refunded" else "stripe_dispute"
            info = {"event_id": evt_id, "type": etype, "status": obj.get("status"), "amount": obj.get("amount"),
                    "amount_refunded": obj.get("amount_refunded"), "reason": obj.get("reason"), "at": now.isoformat()}
            if pi:
                await db.payment_transactions.update_one({"stripe_payment_intent_id": pi}, {"$push": {f"{field}_events": info}})
    finally:
        await db.stripe_webhook_events.update_one({"event_id": evt_id}, {"$set": {"status": "processed", "processed_at": datetime.now(timezone.utc).isoformat()}})
    return {"status": "ok"}


# ---------- Donations (Stripe one-time, credits in-app points: 1 RON = 1 point) ----------
DONATION_MIN_RON = float(os.environ.get("DONATION_MIN_RON", "10"))
DONATION_MAX_RON = float(os.environ.get("DONATION_MAX_RON", "5000"))


class DonationRequest(BaseModel):
    amount: float
    origin_url: str


@api_router.post("/payments/donate")
async def create_donation(body: DonationRequest, request: Request, user: dict = Depends(get_current_user)):
    if not STRIPE_API_KEY:
        raise HTTPException(status_code=500, detail="Stripe nu este configurat")
    ds = await db.settings.find_one({"key": "donate"})
    donate_enabled = True if not ds else bool(ds.get("enabled", True))
    if not donate_enabled and user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Donațiile sunt dezactivate momentan")
    try:
        amount = round(float(body.amount), 2)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Sumă invalidă")
    if amount < DONATION_MIN_RON or amount > DONATION_MAX_RON:
        raise HTTPException(status_code=400, detail=f"Suma trebuie să fie între {int(DONATION_MIN_RON)} și {int(DONATION_MAX_RON)} RON")
    base_points = int(amount)  # 1 RON = 1 punct
    bs = await db.settings.find_one({"key": "donation_bonus"})
    bonus_percent = max(0.0, float(bs.get("percent", 0))) if bs else 0.0
    points = int(round(base_points * (1 + bonus_percent / 100)))
    origin = body.origin_url.rstrip("/")
    success_url = f"{origin}/payment/success?session_id={{CHECKOUT_SESSION_ID}}"
    cancel_url = f"{origin}/doneaza"
    host_url = str(request.base_url)
    webhook_url = f"{host_url}api/webhook/stripe"
    stripe.api_key = STRIPE_API_KEY
    if "sk_test_emergent" in STRIPE_API_KEY:
        stripe.api_base = "https://integrations.emergentagent.com/stripe"
    else:
        stripe.api_base = "https://api.stripe.com"
    try:
        session = stripe.checkout.Session.create(
            mode="payment",
            payment_method_types=["card"],
            line_items=[{
                "price_data": {
                    "currency": PLUS_CURRENCY,
                    "product_data": {
                        "name": "Donație Cartoonix",
                        "description": f"Mulțumim pentru susținere! Primești {points} NIX în platformă." + (f" (include bonus +{bonus_percent:g}%)" if bonus_percent > 0 else ""),
                    },
                    "unit_amount": int(round(amount * 100)),
                },
                "quantity": 1,
            }],
            customer_email=user.get("email") or None,
            success_url=success_url,
            cancel_url=cancel_url,
            metadata={"user_id": uid_of(user), "product": "cartoonix_donation", "points": str(points), "webhook_url": webhook_url},
        )
    except Exception as e:
        logger.error(f"stripe donation create failed: {e}")
        raise HTTPException(status_code=500, detail="Nu s-a putut iniția donația. Încearcă din nou.")
    await db.payment_transactions.insert_one({
        "session_id": session.id,
        "user_id": uid_of(user),
        "email": user.get("email"),
        "product": "cartoonix_donation",
        "amount": amount,
        "currency": PLUS_CURRENCY,
        "points": points,
        "base_points": base_points,
        "bonus_percent": bonus_percent,
        "status": "initiated",
        "payment_status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    })
    return {"checkout_url": session.url, "session_id": session.id, "points": points, "base_points": base_points, "bonus_percent": bonus_percent}


# ==================== CHRISTMAS (/craciun) ====================
XMAS_SHOP_ITEMS = [
    {"id": "xs_nix_25", "title": "25 NIX", "cost": 15, "img": "/nix/coin.png", "desc": "Schimbă scrisorile pe 25 NIX.", "prize": {"type": "nix", "n": 25}},
    {"id": "xs_key_2", "title": "2 Event Keys", "cost": 20, "img": "/nix/key.png", "desc": "Două chei pentru roata norocului.", "prize": {"type": "keys", "n": 2}},
    {"id": "xs_nix_100", "title": "100 NIX", "cost": 40, "img": "/nix/pile.png", "desc": "Un teanc de NIX pentru magazin.", "prize": {"type": "nix", "n": 100}},
    {"id": "xs_plus_invite", "title": "Invitație PLUS", "cost": 50, "img": "/nix/scroll.png", "desc": "O invitație Cartoonix PLUS: o folosești tu sau dai codul mai departe. Apare în Inventar.", "prize": {"type": "plus_invite"}},
]


class SantaLetterInput(BaseModel):
    name: str
    wish: str
    notes: Optional[str] = ""


class XmasDonationInput(BaseModel):
    name: str
    amount: float
    message: Optional[str] = ""
    origin_url: str


@api_router.get("/xmas/shop")
async def xmas_shop(user: dict = Depends(get_current_user)):
    fresh = await find_user_by_id(uid_of(user)) or user
    items = [{k: v for k, v in it.items() if k != "prize"} for it in XMAS_SHOP_ITEMS]
    return {"letters": int(fresh.get("xmas_letters", 0) or 0), "items": items, "available": True}


@api_router.post("/xmas/shop/{item_id}/buy")
async def xmas_shop_buy(item_id: str, user: dict = Depends(get_current_user)):
    item = next((it for it in XMAS_SHOP_ITEMS if it["id"] == item_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="Premiul nu există.")
    cost = int(item["cost"])
    # atomic: only spends if the user has enough letters
    upd = await db.users.find_one_and_update(
        {"_id": user["_id"], "xmas_letters": {"$gte": cost}},
        {"$inc": {"xmas_letters": -cost}},
        return_document=True,
    )
    if not upd:
        raise HTTPException(status_code=400, detail=f"Ai nevoie de {cost} scrisori pentru {item['title']}.")
    now_iso = datetime.now(timezone.utc).isoformat()
    await _audit_safe(user=upd, action="debit", asset="LETTER", delta=-cost, balance_after=int(upd.get("xmas_letters", 0)),
                      source="xmas_shop", product=item["title"], quantity=1, purchase_id="xs_" + uuid.uuid4().hex)
    try:
        await _advent_grant(upd, item["prize"], 0, now_iso, source_label=f"Schimbul de scrisori – {item['title']}")
    except Exception as e:
        logger.error(f"Xmas shop grant failed item={item_id}: {e}")
        await db.users.update_one({"_id": user["_id"]}, {"$inc": {"xmas_letters": cost}})  # refund
        raise HTTPException(status_code=500, detail="Nu am putut acorda premiul. Scrisorile ți-au fost returnate.")
    await db.xmas_exchanges.insert_one({"id": str(uuid.uuid4()), "user_id": uid_of(user), "item_id": item_id,
                                        "cost": cost, "created_at": now_iso})
    fresh = await find_user_by_id(uid_of(user)) or upd
    return {"ok": True, "item": item["title"], "letters": int(fresh.get("xmas_letters", 0) or 0), "user": serialize_user(fresh)}


@api_router.post("/xmas/letters")
async def send_santa_letter(data: SantaLetterInput, user: dict = Depends(get_current_user)):
    name = (data.name or "").strip()[:80]
    wish = (data.wish or "").strip()[:2000]
    notes = (data.notes or "").strip()[:2000]
    if not name or not wish:
        raise HTTPException(status_code=400, detail="Completează numele și ce îți dorești de Crăciun.")
    recent = await db.santa_letters.count_documents({"user_id": uid_of(user), "created_at": {"$gte": (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()}})
    if recent >= 3:
        raise HTTPException(status_code=429, detail="Ai trimis deja 3 scrisori azi. Moșul le citește pe toate! 🎅")
    doc = {
        "id": str(uuid.uuid4()), "user_id": uid_of(user), "user_name": user_name(user),
        "user_email": user.get("email", ""), "name": name, "wish": wish, "notes": notes,
        "read": False, "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.santa_letters.insert_one(doc)
    doc.pop("_id", None)
    return {"ok": True, "letter": doc}


@api_router.get("/xmas/letters/mine")
async def my_santa_letters(user: dict = Depends(get_current_user)):
    return await db.santa_letters.find({"user_id": uid_of(user)}, {"_id": 0}).sort("created_at", -1).to_list(50)


@api_router.get("/admin/xmas/letters")
async def admin_santa_letters(admin: dict = Depends(require_admin)):
    return await db.santa_letters.find({}, {"_id": 0}).sort("created_at", -1).to_list(2000)


@api_router.post("/admin/xmas/letters/{letter_id}/read")
async def admin_mark_letter(letter_id: str, admin: dict = Depends(require_admin)):
    doc = await db.santa_letters.find_one({"id": letter_id})
    if not doc:
        raise HTTPException(status_code=404, detail="Scrisoare inexistentă")
    await db.santa_letters.update_one({"id": letter_id}, {"$set": {"read": not doc.get("read", False)}})
    return {"ok": True, "read": not doc.get("read", False)}


@api_router.get("/xmas/donations/summary")
async def xmas_donations_summary():
    agg = await db.xmas_donations.aggregate([
        {"$match": {"status": "paid"}},
        {"$group": {"_id": None, "total": {"$sum": "$amount"}, "count": {"$sum": 1}}},
    ]).to_list(1)
    row = agg[0] if agg else {}
    return {"total": round(float(row.get("total", 0) or 0), 2), "count": int(row.get("count", 0) or 0), "currency": PLUS_CURRENCY}


@api_router.post("/xmas/donate")
async def xmas_donate(data: XmasDonationInput, request: Request, user: dict = Depends(get_current_user)):
    if not STRIPE_API_KEY:
        raise HTTPException(status_code=500, detail="Stripe nu este configurat")
    name = (data.name or "").strip()[:80]
    message = (data.message or "").strip()[:1000]
    if not name:
        raise HTTPException(status_code=400, detail="Introdu numele tău.")
    try:
        amount = round(float(data.amount), 2)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Sumă invalidă")
    if amount < DONATION_MIN_RON or amount > DONATION_MAX_RON:
        raise HTTPException(status_code=400, detail=f"Suma trebuie să fie între {int(DONATION_MIN_RON)} și {int(DONATION_MAX_RON)} RON")
    origin = data.origin_url.rstrip("/")
    webhook_url = f"{str(request.base_url)}api/webhook/stripe"
    _stripe_configure()
    try:
        session = stripe.checkout.Session.create(
            mode="payment",
            payment_method_types=["card"],
            line_items=[{
                "price_data": {
                    "currency": PLUS_CURRENCY,
                    "product_data": {
                        "name": "Donație de Crăciun — Cartoonix pentru familii",
                        "description": "100% din sumă se transformă în pachete cu alimente livrate de Cartoonix familiilor nevoiașe.",
                    },
                    "unit_amount": int(round(amount * 100)),
                },
                "quantity": 1,
            }],
            customer_email=user.get("email") or None,
            success_url=f"{origin}/craciun/donatii?session_id={{CHECKOUT_SESSION_ID}}",
            cancel_url=f"{origin}/craciun/donatii",
            metadata={"user_id": uid_of(user), "product": "xmas_charity", "webhook_url": webhook_url},
        )
    except Exception as e:
        logger.error(f"stripe xmas donation create failed: {e}")
        raise HTTPException(status_code=500, detail="Nu s-a putut iniția donația. Încearcă din nou.")
    now = datetime.now(timezone.utc).isoformat()
    await db.payment_transactions.insert_one({
        "session_id": session.id, "user_id": uid_of(user), "email": user.get("email"),
        "product": "xmas_charity", "amount": amount, "currency": PLUS_CURRENCY,
        "status": "initiated", "payment_status": "pending", "created_at": now, "updated_at": now,
    })
    await db.xmas_donations.insert_one({
        "id": str(uuid.uuid4()), "session_id": session.id, "user_id": uid_of(user),
        "user_name": user_name(user), "user_email": user.get("email", ""),
        "name": name, "amount": amount, "currency": PLUS_CURRENCY, "message": message,
        "status": "pending", "created_at": now,
    })
    return {"checkout_url": session.url, "session_id": session.id}


@api_router.get("/admin/xmas/donations")
async def admin_xmas_donations(admin: dict = Depends(require_admin)):
    docs = await db.xmas_donations.find({}, {"_id": 0}).sort("created_at", -1).to_list(2000)
    total = round(sum(float(d.get("amount", 0) or 0) for d in docs if d.get("status") == "paid"), 2)
    return {"donations": docs, "total_paid": total, "currency": PLUS_CURRENCY}


@api_router.get("/points/me")
async def points_me(user: dict = Depends(get_current_user)):
    fresh = await find_user_by_id(uid_of(user)) or user
    history = await db.points_ledger.find({"user_id": uid_of(user)}).sort("created_at", -1).to_list(100)
    for h in history:
        h.pop("_id", None)
    return {"points": int(fresh.get("points", 0)), "history": history}


# ---------- Rewards shop + vouchers ----------
# Products are hardcoded for now (per product decision). Costs are server-authoritative.
REWARD_PRODUCTS = {
    "plus_invite":   {"title": "Invitație Cartoonix PLUS", "cost": 500, "kind": "plus_invite",
                      "desc": "Un cod PLUS pe viață pe care îl poți dărui unui prieten."},
    "cinema_ticket": {"title": "Bilet cinema", "cost": 400, "kind": "manual",
                      "desc": "Un bilet la cinema. Îl onorăm manual după revendicare."},
    "emag_voucher":  {"title": "Voucher eMAG 100 RON", "cost": 250, "kind": "manual",
                      "desc": "Voucher eMAG în valoare de 100 RON."},
}

# NIX shop — auto-granted items shown in /lobby/rewards, grouped by category.
# limit + window_hours: max `limit` purchases per rolling `window_hours` window
# (window_hours = 0 means a lifetime limit, e.g. one-time avatars).
SHOP_CATALOG = {
    "key_1": {"category": "key", "title": "Event Key", "cost": 20, "kind": "keys", "keys": 1,
              "desc": "O cheie Event Key pentru evenimente.", "img": "/nix/key.png",
              "limit": 3, "window_hours": 24},
    "key_3": {"category": "key", "title": "3× Event Key", "cost": 50, "kind": "keys", "keys": 3,
              "desc": "Trei Event Keys pentru evenimente.", "img": "/nix/key.png",
              "limit": 3, "window_hours": 24},
    "key_5": {"category": "key", "title": "5× Event Key", "cost": 75, "kind": "keys", "keys": 5,
              "desc": "Cinci Event Keys pentru evenimente.", "img": "/nix/key.png",
              "limit": 3, "window_hours": 24},
    "avatar_xmas_snowman": {"category": "limited", "title": "Avatar: Omul de Zăpadă", "cost": 50, "kind": "avatar",
                            "avatar": "/xmas/avatar-snowman.svg", "desc": "Avatar animat de Crăciun cu un om de zăpadă vesel. Ediție limitată.",
                            "img": "/xmas/avatar-snowman.svg", "limit": 1, "window_hours": 0},
    "avatar_xmas_squirtle": {"category": "limited", "title": "Avatar: Squirtle de Crăciun", "cost": 50, "kind": "avatar",
                             "avatar": "/xmas/avatar-squirtle.svg", "desc": "Avatar animat de Crăciun cu Squirtle și bastonaș. Ediție limitată.",
                             "img": "/xmas/avatar-squirtle.svg", "limit": 1, "window_hours": 0},
    "frame_xmas_lights": {"category": "limited", "title": "Ramă: Instalația de Crăciun", "cost": 50, "kind": "frame",
        "frame": "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/9cace94f7bcc0595_animated.png",
        "desc": "Ramă avatar animată cu beculețe de Crăciun colorate. Ediție limitată.", "img": "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/9cace94f7bcc0595_animated.png", "limit": 1, "window_hours": 0},
    "frame_snowy_pinecones": {"category": "limited", "title": "Ramă: Crenguțe cu Conuri", "cost": 50, "kind": "frame",
        "frame": "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/2388f12772a3abc0_animated.png",
        "desc": "Ramă avatar animată cu crenguțe înzăpezite, conuri și fundiță aurie. Ediție limitată.", "img": "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/2388f12772a3abc0_animated.png", "limit": 1, "window_hours": 0},
    "frame_lofi_headphones": {"category": "limited", "title": "Ramă: Căști LOFI", "cost": 50, "kind": "frame",
        "frame": "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/bbb577b34d856dca_animated.png",
        "desc": "Ramă avatar animată cu căști LOFI și fular roșu. Ediție limitată.", "img": "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/bbb577b34d856dca_animated.png", "limit": 1, "window_hours": 0},
    "frame_snow_leopard": {"category": "limited", "title": "Ramă: Leopardul Zăpezilor", "cost": 50, "kind": "frame",
        "frame": "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/1805bf3da20fdbe0_animated.png",
        "desc": "Ramă avatar animată cu urechi și coadă de leopard al zăpezilor. Ediție limitată.", "img": "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/1805bf3da20fdbe0_animated.png", "limit": 1, "window_hours": 0},
}


async def _shop_timestamps_for_user(uid: str):
    """Returns {item_id: [iso_timestamps...]} for a user's shop purchases."""
    state = {}
    async for p in db.shop_purchases.find({"user_id": uid}):
        state.setdefault(p.get("item_id"), []).append(p.get("created_at"))
    return state


def _recent_in_window(timestamps, window_hours):
    """Timestamps within the rolling window (all of them if window_hours == 0)."""
    ts = [t for t in (timestamps or []) if t]
    if window_hours <= 0:
        return sorted(ts)
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=window_hours)).isoformat()
    return sorted([t for t in ts if t >= cutoff])


def _shop_items_payload(state: dict, event_avatars: list, frames_unlocked: list):
    items = []
    for iid, it in SHOP_CATALOG.items():
        window = int(it.get("window_hours", 0))
        limit = int(it["limit"])
        recent = _recent_in_window(state.get(iid, []), window)
        count = len(recent)
        at_limit = count >= limit
        next_at = None
        if at_limit and window > 0 and recent:
            # the window frees up when the OLDEST purchase in the window ages out
            try:
                next_at = (datetime.fromisoformat(recent[0]) + timedelta(hours=window)).isoformat()
            except Exception:
                next_at = None
        items.append({
            "id": iid, "category": it["category"], "title": it["title"], "cost": it["cost"],
            "kind": it["kind"], "desc": it["desc"], "img": it.get("img"),
            "keys": it.get("keys", 0), "avatar": it.get("avatar"), "frame": it.get("frame"),
            "max_per_user": limit, "window_hours": window,
            "purchased_count": count,
            "sold_out": at_limit,
            "next_available_at": next_at,
            "owned": bool((it.get("avatar") and it["avatar"] in (event_avatars or []))
                          or (it.get("frame") and it["frame"] in (frames_unlocked or []))),
        })
    return items


_VOUCHER_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no ambiguous I/O/0/1


def _gen_voucher_code() -> str:
    grp = lambda: "".join(secrets.choice(_VOUCHER_ALPHABET) for _ in range(3))
    return f"{grp()}-{grp()}-{grp()}"


async def _new_unique_voucher_code() -> str:
    for _ in range(20):
        code = _gen_voucher_code()
        if not await db.vouchers.find_one({"code": code}):
            return code
    return _gen_voucher_code()


@api_router.get("/rewards")
async def get_rewards(user: dict = Depends(get_current_user)):
    fresh = await find_user_by_id(uid_of(user)) or user
    uid = uid_of(user)
    claims = await db.reward_claims.find({"user_id": uid}).sort("created_at", -1).to_list(50)
    for c in claims:
        c.pop("_id", None)
    # A won PLUS invitation disappears once its voucher code has been used (by anyone).
    codes = [c.get("voucher_code") for c in claims if c.get("kind") == "plus_invite" and c.get("voucher_code")]
    used_codes = set()
    if codes:
        async for v in db.vouchers.find({"code": {"$in": codes}}):
            if int(v.get("used_count", 0)) >= 1:
                used_codes.add(v["code"])
    claims = [c for c in claims if not (c.get("kind") == "plus_invite" and c.get("voucher_code") in used_codes)]
    products = [{"id": pid, **{k: p[k] for k in ("title", "cost", "kind", "desc")}}
                for pid, p in REWARD_PRODUCTS.items()]
    shop_state = await _shop_timestamps_for_user(uid)
    shop = _shop_items_payload(shop_state, fresh.get("event_avatars") or [], fresh.get("frames_unlocked") or [])
    return {
        "points": int(fresh.get("points", 0)),
        "spins": int(fresh.get("spins", 0)),
        "plus": user_is_plus(fresh),
        "products": products,
        "shop": shop,
        "claims": claims,
        "claimed_count": len(claims),
    }


class ShopPurchase(BaseModel):
    item_id: str


@api_router.post("/shop/purchase")
async def shop_purchase(body: ShopPurchase, user: dict = Depends(get_current_user)):
    from pymongo import ReturnDocument
    item = SHOP_CATALOG.get(body.item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Produs inexistent")
    uid = uid_of(user)
    window = int(item.get("window_hours", 0))
    limit = int(item["limit"])
    if item.get("kind") == "avatar" and item.get("avatar") in (user.get("event_avatars") or []):
        raise HTTPException(status_code=400, detail="Deții deja acest avatar")
    if item.get("kind") == "frame" and item.get("frame") in (user.get("frames_unlocked") or []):
        raise HTTPException(status_code=400, detail="Deții deja această ramă")
    # Rolling-window limit: at most `limit` purchases per `window_hours` (lifetime if 0).
    all_ts = []
    async for p in db.shop_purchases.find({"user_id": uid, "item_id": body.item_id}):
        if p.get("created_at"):
            all_ts.append(p["created_at"])
    recent = _recent_in_window(all_ts, window)
    if len(recent) >= limit:
        if window > 0 and recent:
            try:
                ready_at = datetime.fromisoformat(recent[0]) + timedelta(hours=window)
                now = datetime.now(timezone.utc)
                if now < ready_at:
                    mins = int((ready_at - now).total_seconds() // 60)
                    hrs = mins // 60
                    when = f"{hrs}h {mins % 60}min" if hrs else f"{mins} min"
                    raise HTTPException(status_code=400, detail=f"Ai cumpărat deja de {limit} ori în ultimele 24h. Revino peste {when}")
            except HTTPException:
                raise
            except Exception:
                pass
        raise HTTPException(status_code=400, detail="Ai atins limita de achiziții pentru acest produs")
    cost = int(item["cost"])
    updated = await db.users.find_one_and_update(
        {"_id": user["_id"], "points": {"$gte": cost}},
        {"$inc": {"points": -cost}},
        return_document=ReturnDocument.AFTER,
    )
    if not updated:
        raise HTTPException(status_code=400, detail="Nu ai suficient NIX pentru acest produs")
    now_iso = datetime.now(timezone.utc).isoformat()
    purchase_id = "shp_" + uuid.uuid4().hex
    await _audit_safe(user=updated, action="debit", asset="NIX", delta=-cost, balance_after=int(updated.get("points", 0)),
                      source="shop", product=item["title"], quantity=1, purchase_id=purchase_id,
                      details={"item_id": body.item_id, "kind": item["kind"]})
    granted = {"kind": item["kind"]}
    if item["kind"] == "keys":
        n = int(item.get("keys", 0))
        await _inc_balance(user, "spins", n, source="shop", product=f"{n} Mystery Box key(s) from '{item['title']}'",
                           quantity=n, purchase_id=purchase_id)
        granted["keys"] = n
    elif item["kind"] == "avatar":
        await db.users.update_one({"_id": user["_id"]}, {"$addToSet": {"event_avatars": item["avatar"]}})
        granted["avatar"] = item["avatar"]
    elif item["kind"] == "frame":
        await db.users.update_one({"_id": user["_id"]}, {"$addToSet": {"frames_unlocked": item["frame"]}})
        granted["frame"] = item["frame"]
    await db.shop_purchases.insert_one({
        "user_id": uid, "user_name": user_name(user), "item_id": body.item_id,
        "title": item["title"], "cost": cost, "created_at": now_iso, "purchase_id": purchase_id,
    })
    await db.points_ledger.insert_one({
        "user_id": uid, "type": "shop", "points": -cost,
        "item_id": body.item_id, "item_title": item["title"], "created_at": now_iso,
        "balance_before": int(updated.get("points", 0)) + cost, "balance_after": int(updated.get("points", 0)),
        "purchase_id": purchase_id,
    })
    fresh = await find_user_by_id(uid) or user
    shop_state = await _shop_timestamps_for_user(uid)
    shop = _shop_items_payload(shop_state, fresh.get("event_avatars") or [], fresh.get("frames_unlocked") or [])
    return {
        "ok": True, "granted": granted,
        "points": int(fresh.get("points", 0)), "spins": int(fresh.get("spins", 0)),
        "shop": shop,
    }


class RedeemProduct(BaseModel):
    product_id: str


@api_router.post("/rewards/redeem")
async def redeem_product(body: RedeemProduct, user: dict = Depends(get_current_user)):
    from pymongo import ReturnDocument
    prod = REWARD_PRODUCTS.get(body.product_id)
    if not prod:
        raise HTTPException(status_code=404, detail="Produs inexistent")
    cost = int(prod["cost"])
    # atomic point deduction — guards against negative balance / double spend
    updated = await db.users.find_one_and_update(
        {"_id": user["_id"], "points": {"$gte": cost}},
        {"$inc": {"points": -cost}},
        return_document=ReturnDocument.AFTER,
    )
    if not updated:
        raise HTTPException(status_code=400, detail="Nu ai suficient NIX pentru această recompensă")
    uid = uid_of(user)
    now_iso = datetime.now(timezone.utc).isoformat()
    oid = ObjectId()
    await db.points_ledger.insert_one({
        "user_id": uid, "type": "reward", "points": -cost,
        "product_id": body.product_id, "product_title": prod["title"], "created_at": now_iso,
        "balance_before": int(updated.get("points", 0)) + cost, "balance_after": int(updated.get("points", 0)),
        "purchase_id": str(oid),
    })
    await _audit_safe(user=updated, action="debit", asset="NIX", delta=-cost, balance_after=int(updated.get("points", 0)),
                      source="reward", product=prod["title"], quantity=1, purchase_id=str(oid),
                      details={"product_id": body.product_id, "kind": prod["kind"]})
    claim = {
        "_id": oid, "id": str(oid), "user_id": uid,
        "user_name": user_name(user), "user_email": user.get("email", ""),
        "product_id": body.product_id, "product_title": prod["title"], "cost": cost,
        "kind": prod["kind"], "status": "processing", "voucher_code": None, "created_at": now_iso,
    }
    # PLUS invite -> auto-generate a giftable PLUS voucher (universal, single total use)
    if prod["kind"] == "plus_invite":
        code = await _new_unique_voucher_code()
        await db.vouchers.insert_one({
            "code": code, "type": "plus", "points": 0, "scope": "universal",
            "target_user_id": None, "max_uses": 1, "used_count": 0, "active": True,
            "note": f"Invitație PLUS revendicată de {user_name(user) or user.get('email','')}",
            "source": "reward", "created_by": uid, "created_at": now_iso,
        })
        claim["voucher_code"] = code
        claim["status"] = "fulfilled"
        claim["fulfilled_at"] = now_iso
    await db.reward_claims.insert_one(claim)
    claim.pop("_id", None)
    return {"ok": True, "points": int(updated.get("points", 0)), "claim": claim}


class RedeemCode(BaseModel):
    code: str


@api_router.post("/rewards/preview-code")
async def preview_code(body: RedeemCode, user: dict = Depends(get_current_user)):
    """Validate a code WITHOUT consuming it, returning what it grants."""
    code = (body.code or "").strip().upper()
    if not code:
        raise HTTPException(status_code=400, detail="Introdu un cod")
    v = await db.vouchers.find_one({"code": code})
    if not v or not v.get("active", True):
        raise HTTPException(status_code=400, detail="Cod invalid sau inactiv")
    uid = uid_of(user)
    if v.get("type") == "plus" and user_is_plus(user):
        raise HTTPException(status_code=400, detail="Ai deja acces PLUS activ. Poți dărui codul altcuiva.")
    scope = v.get("scope", "universal")
    if scope == "specific":
        if v.get("target_user_id") and v["target_user_id"] != uid:
            raise HTTPException(status_code=400, detail="Acest cod nu îți este destinat")
        if int(v.get("used_count", 0)) >= 1:
            raise HTTPException(status_code=400, detail="Acest cod a fost deja folosit")
    else:
        if await db.voucher_redemptions.find_one({"code": code, "user_id": uid}):
            raise HTTPException(status_code=400, detail="Ai folosit deja acest cod")
        mx = v.get("max_uses")
        if mx is not None and int(v.get("used_count", 0)) >= int(mx):
            raise HTTPException(status_code=400, detail="Acest cod și-a atins limita de utilizări")
    vtype = v.get("type")
    reward = {"type": vtype}
    if vtype == "plus":
        reward["title"] = "Acces Cartoonix PLUS pe viață"
        reward["desc"] = "Deblochezi toate beneficiile premium, permanent."
    elif vtype == "points":
        pts = int(v.get("points", 0))
        reward["points"] = pts
        reward["title"] = f"{pts} NIX"
        reward["desc"] = "Monedă care se adaugă instant în portofelul tău."
    elif vtype == "keys":
        n = int(v.get("keys", 0))
        reward["keys"] = n
        reward["title"] = f"{n} {'Event Key' if n == 1 else 'Event Keys'}"
        reward["desc"] = "Le folosești în /spin pentru a deschide cutii misterioase."
    else:
        reward["title"] = "Recompensă specială"
        reward["desc"] = "Un cadou din partea echipei Cartoonix."
    return {"ok": True, "code": code, "reward": reward}


@api_router.post("/rewards/redeem-code")
async def redeem_code(body: RedeemCode, user: dict = Depends(get_current_user)):
    code = (body.code or "").strip().upper()
    if not code:
        raise HTTPException(status_code=400, detail="Introdu un cod")
    v = await db.vouchers.find_one({"code": code})
    if not v or not v.get("active", True):
        raise HTTPException(status_code=400, detail="Cod invalid sau inactiv")
    uid = uid_of(user)
    if v.get("type") == "plus" and user_is_plus(user):
        raise HTTPException(status_code=400, detail="Ai deja acces PLUS activ. Poți dărui codul altcuiva.")
    scope = v.get("scope", "universal")
    if scope == "specific":
        if v.get("target_user_id") and v["target_user_id"] != uid:
            raise HTTPException(status_code=400, detail="Acest cod nu îți este destinat")
        if int(v.get("used_count", 0)) >= 1:
            raise HTTPException(status_code=400, detail="Acest cod a fost deja folosit")
    else:
        if await db.voucher_redemptions.find_one({"code": code, "user_id": uid}):
            raise HTTPException(status_code=400, detail="Ai folosit deja acest cod")
        mx = v.get("max_uses")
        if mx is not None and int(v.get("used_count", 0)) >= int(mx):
            raise HTTPException(status_code=400, detail="Acest cod și-a atins limita de utilizări")
    # claim a usage slot atomically (guards the total limit)
    guard = {"code": code, "active": True}
    if scope == "specific":
        guard["used_count"] = {"$lt": 1}
    elif v.get("max_uses") is not None:
        guard["used_count"] = {"$lt": int(v["max_uses"])}
    res = await db.vouchers.update_one(guard, {"$inc": {"used_count": 1}})
    if res.modified_count == 0:
        raise HTTPException(status_code=400, detail="Acest cod nu mai este disponibil")
    now_iso = datetime.now(timezone.utc).isoformat()
    vtype = v.get("type")
    granted = {"type": vtype}
    if vtype == "plus":
        await db.users.update_one({"_id": user["_id"]}, {"$set": {"subscription": "plus"}})
        granted["plus"] = True
    elif vtype == "points":
        pts = int(v.get("points", 0))
        after = await _inc_balance(user, "points", pts, source="voucher", product=f"Voucher {code}", quantity=pts, purchase_id=code)
        await db.points_ledger.insert_one({
            "user_id": uid, "type": "voucher", "points": pts,
            "code": code, "created_at": now_iso, "balance_before": (after or 0) - pts, "balance_after": after,
        })
        granted["points"] = pts
    elif vtype == "keys":
        n = int(v.get("keys", 0))
        await _inc_balance(user, "spins", n, source="voucher", product=f"Voucher {code}", quantity=n, purchase_id=code)
        granted["keys"] = n
    await db.voucher_redemptions.insert_one({
        "code": code, "user_id": uid, "user_name": user_name(user),
        "user_email": user.get("email", ""), "type": vtype,
        "points": int(v.get("points", 0)) if vtype == "points" else 0,
        "keys": int(v.get("keys", 0)) if vtype == "keys" else 0,
        "redeemed_at": now_iso,
    })
    fresh = await find_user_by_id(uid) or user
    return {"ok": True, "granted": granted, "points": int(fresh.get("points", 0)), "spins": int(fresh.get("spins", 0)), "plus": user_is_plus(fresh)}


# ---------- Feedback survey (one per user, rewards 10 NIX + 1 key) ----------
FEEDBACK_REWARD_POINTS = 10
FEEDBACK_REWARD_KEYS = 1


class FeedbackSubmit(BaseModel):
    answers: dict


@api_router.get("/feedback/status")
async def feedback_status(user: dict = Depends(get_current_user)):
    existing = await db.feedback.find_one({"user_id": uid_of(user)})
    return {"submitted": bool(existing)}


@api_router.post("/feedback")
async def submit_feedback(data: FeedbackSubmit, user: dict = Depends(get_current_user)):
    if not isinstance(data.answers, dict) or len(data.answers) == 0:
        raise HTTPException(status_code=400, detail="Formularul este gol")
    uid = uid_of(user)
    now_iso = datetime.now(timezone.utc).isoformat()
    # atomic one-per-user guard: only the first insert wins the reward
    res = await db.feedback.update_one(
        {"user_id": uid},
        {"$setOnInsert": {
            "user_id": uid, "user_name": user_name(user),
            "user_email": user.get("email", ""), "answers": data.answers,
            "created_at": now_iso,
            "reward_points": FEEDBACK_REWARD_POINTS, "reward_keys": FEEDBACK_REWARD_KEYS,
        }},
        upsert=True,
    )
    if res.upserted_id is None:
        raise HTTPException(status_code=400, detail="Ai completat deja acest formular. Mulțumim!")
    after = await _inc_balance(user, "points", FEEDBACK_REWARD_POINTS, source="feedback", product="Feedback reward",
                               quantity=FEEDBACK_REWARD_POINTS)
    if FEEDBACK_REWARD_KEYS:
        await _inc_balance(user, "spins", FEEDBACK_REWARD_KEYS, source="feedback", product="Feedback reward (keys)",
                           quantity=FEEDBACK_REWARD_KEYS)
    await db.points_ledger.insert_one({
        "user_id": uid, "type": "feedback", "points": FEEDBACK_REWARD_POINTS,
        "created_at": now_iso, "balance_before": (after or 0) - FEEDBACK_REWARD_POINTS, "balance_after": after,
    })
    fresh = await find_user_by_id(uid) or user
    return {
        "ok": True,
        "reward": {"points": FEEDBACK_REWARD_POINTS, "keys": FEEDBACK_REWARD_KEYS},
        "points": int(fresh.get("points", 0)), "spins": int(fresh.get("spins", 0)),
    }


@api_router.get("/admin/feedback")
async def admin_list_feedback(admin: dict = Depends(require_admin)):
    docs = await db.feedback.find({}).sort("created_at", -1).to_list(2000)
    for d in docs:
        d.pop("_id", None)
    return docs



class ClaimAvatarInput(BaseModel):
    claim_id: str


@api_router.post("/rewards/claim-avatar")
async def claim_avatar_reward(data: ClaimAvatarInput, user: dict = Depends(get_current_user)):
    claim = await db.reward_claims.find_one({"id": data.claim_id, "user_id": uid_of(user), "kind": "avatar_unlock"})
    if not claim:
        raise HTTPException(status_code=404, detail="Recompensă inexistentă")
    if claim.get("unlocked"):
        raise HTTPException(status_code=400, detail="Avatar deja deblocat")
    avatar_path = claim.get("avatar_path")
    await db.users.update_one({"_id": user["_id"]}, {"$addToSet": {"event_avatars": avatar_path}})
    await db.reward_claims.update_one({"_id": claim["_id"]}, {"$set": {"unlocked": True}})
    fresh = await find_user_by_id(uid_of(user))
    return {"ok": True, "user": serialize_user(fresh)}


# ---------- Spin the Wheel ----------
# Display order of the wheel slices (fixed). Weights are server-side only (never exposed).
SPIN_SEGMENTS = [
    {"key": "retry", "label": "Mai încearcă", "color": "#3a2a12", "text": "#f0d8a8"},
    {"key": "p5",    "label": "5 NIX",     "color": "#1f4d3a", "text": "#c9ffe6"},
    {"key": "frame_globe", "label": "Ramă Glob de Zăpadă", "color": "#12405e", "text": "#e0f2ff"},
    {"key": "p10",   "label": "10 NIX",    "color": "#12405e", "text": "#c7e9ff"},
    {"key": "p15",   "label": "15 NIX",    "color": "#5e3a12", "text": "#ffe0b8"},
    {"key": "retry", "label": "Mai încearcă", "color": "#3a1220", "text": "#ffc7d6"},
    {"key": "p50",   "label": "50 NIX",    "color": "#5e5012", "text": "#fff3b0"},
    {"key": "key",   "label": "1 Cheie",    "color": "#4a3a0a", "text": "#ffe08a"},
    {"key": "letter","label": "1 Scrisoare", "color": "#5e1220", "text": "#ffd0d6"},
    {"key": "plus",  "label": "Invitație PLUS","color": "#5e1220", "text": "#ffd0d6"},
    {"key": "avatar_santa", "label": "Avatar Moș Crăciun","color": "#5e0a1a", "text": "#ffd0d6"},
    {"key": "frame_cat", "label": "Ramă Pisicuța","color": "#5e2f0a", "text": "#ffcf9e"},
]

# prize key -> weight. "plus", "key", "letter", "retry" and mythic cosmetics handled specially.
SPIN_PRIZES = [
    ("retry", 12),
    ("p5", 20),
    ("key", 15),
    ("letter", 25),
    ("p10", 12),
    ("p15", 7),
    ("p50", 4),
    ("plus", 2),
    ("avatar_santa", 2),
    ("frame_cat", 2),
    ("frame_globe", 2),
]
SPIN_DEFAULT_WEIGHTS = {k: w for k, w in SPIN_PRIZES}
SPIN_LABELS = {"retry": "Mai încearcă", "p5": "5 NIX", "key": "1 Event Key", "letter": "1 Scrisoare de Crăciun", "p10": "10 NIX", "p15": "15 NIX", "p50": "50 NIX", "plus": "Invitație PLUS", "avatar_santa": "Avatar Moș Crăciun (MITIC)", "frame_cat": "Ramă: Pisicuța Jucăușă (MITIC)", "frame_globe": "Ramă: Glob de Zăpadă (MITIC)"}
_SPIN_POINTS = {"p5": 5, "p10": 10, "p15": 15, "p50": 50}
SPIN_AVATAR_SANTA = "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/607eee3eb931246d_Magical%20Santa%20Avatar%20with%20Golden%20Sparkles.png"
SPIN_FRAMES = {
    "frame_cat": ("https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/a7345c7f3c36ed9f_animated.png", "Ramă: Pisicuța Jucăușă"),
    "frame_globe": ("https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/356e18061d77dc96_animated.png", "Ramă: Glob de Zăpadă"),
}
SPIN_LETTER_IMG = "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/bd52d7a84a64dcfc_Glossy%20Christmas%20Letter%20to%20Santa%20%281%29.png"


async def _get_spin_weights() -> dict:
    doc = await db.settings.find_one({"_id": "spin_config"})
    w = (doc or {}).get("weights") or {}
    return {k: int(w.get(k, SPIN_DEFAULT_WEIGHTS[k])) for k in SPIN_DEFAULT_WEIGHTS}


def _pick_spin_prize(weights: dict) -> str:
    total = sum(max(0, int(v)) for v in weights.values())
    if total <= 0:
        return "retry"
    r = secrets.randbelow(total)
    acc = 0
    for key in SPIN_DEFAULT_WEIGHTS:
        acc += max(0, int(weights.get(key, 0)))
        if r < acc:
            return key
    return "retry"


def _segment_index_for(key: str) -> int:
    idxs = [i for i, s in enumerate(SPIN_SEGMENTS) if s["key"] == key]
    return secrets.choice(idxs) if idxs else 0


@api_router.get("/spin")
async def get_spin(user: dict = Depends(get_current_user)):
    fresh = await find_user_by_id(uid_of(user)) or user
    segments = [{"label": s["label"], "color": s["color"], "text": s["text"]} for s in SPIN_SEGMENTS]
    return {"spins": int(fresh.get("spins", 0)), "segments": segments, "enabled": (await _spin_enabled()) or user.get("role") == "admin", "admin_preview": user.get("role") == "admin" and not await _spin_enabled()}


@api_router.post("/spin")
async def do_spin(user: dict = Depends(get_current_user)):
    from pymongo import ReturnDocument
    if not await _spin_enabled() and user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Roata norocului nu este disponibilă momentan.")
    # atomically consume one spin (guards against double-spend / no spins)
    updated = await db.users.find_one_and_update(
        {"_id": user["_id"], "spins": {"$gte": 1}},
        {"$inc": {"spins": -1}},
        return_document=ReturnDocument.AFTER,
    )
    if not updated:
        raise HTTPException(status_code=400, detail="Nu mai ai rotiri. Cere-i unui admin să îți ofere una!")
    uid = uid_of(user)
    now_iso = datetime.now(timezone.utc).isoformat()
    weights = await _get_spin_weights()
    key = _pick_spin_prize(weights)
    seg_index = _segment_index_for(key)
    result = {"key": key, "label": SPIN_SEGMENTS[seg_index]["label"], "type": "retry"}
    spin_id = "spn_" + uuid.uuid4().hex
    await _audit_safe(user=updated, action="key_use", asset="KEY", delta=-1, balance_after=int(updated.get("spins", 0)),
                      source="spin", product=f"Mystery Box opened -> reward: {SPIN_SEGMENTS[seg_index]['label']}",
                      quantity=1, purchase_id=spin_id, details={"reward_key": key, "reward_label": SPIN_SEGMENTS[seg_index]["label"]})

    if key in _SPIN_POINTS:
        pts = _SPIN_POINTS[key]
        after = await _inc_balance(user, "points", pts, source="spin", product="Mystery Box reward (NIX)",
                                   quantity=pts, purchase_id=spin_id)
        await db.points_ledger.insert_one({
            "user_id": uid, "type": "spin", "points": pts, "created_at": now_iso,
            "balance_before": (after or 0) - pts, "balance_after": after, "purchase_id": spin_id,
        })
        result.update({"type": "points", "points": pts})
    elif key == "key":
        await _inc_balance(user, "spins", 1, source="spin", product="Mystery Box reward (1 key)", purchase_id=spin_id)
        result.update({"type": "key", "keys": 1})
    elif key == "letter":
        await db.users.update_one({"_id": user["_id"]}, {"$inc": {"xmas_letters": 1}})
        result.update({"type": "letter", "letters": 1})
    elif key == "plus":
        code = await _new_unique_voucher_code()
        await db.vouchers.insert_one({
            "code": code, "type": "plus", "points": 0, "scope": "universal",
            "target_user_id": None, "max_uses": 1, "used_count": 0, "active": True,
            "note": f"Invitație PLUS câștigată la roată de {user_name(user) or user.get('email','')}",
            "source": "spin", "created_by": uid, "created_at": now_iso,
        })
        oid = ObjectId()
        await db.reward_claims.insert_one({
            "_id": oid, "id": str(oid), "user_id": uid,
            "user_name": user_name(user), "user_email": user.get("email", ""),
            "product_id": "spin_plus_invite", "product_title": "Invitație Cartoonix PLUS (roată)",
            "cost": 0, "kind": "plus_invite", "status": "fulfilled",
            "voucher_code": code, "created_at": now_iso, "fulfilled_at": now_iso,
        })
        result.update({"type": "plus", "voucher_code": code})
    elif key == "avatar_santa":
        await db.users.update_one({"_id": user["_id"]}, {"$addToSet": {"event_avatars": SPIN_AVATAR_SANTA}})
        oid = ObjectId()
        await db.reward_claims.insert_one({
            "_id": oid, "id": str(oid), "user_id": uid,
            "user_name": user_name(user), "user_email": user.get("email", ""),
            "product_id": "spin_avatar_santa", "product_title": "Avatar Moș Crăciun (roată, MITIC)",
            "cost": 0, "kind": "avatar_unlock", "status": "fulfilled",
            "avatar_path": SPIN_AVATAR_SANTA, "unlocked": True,
            "created_at": now_iso, "fulfilled_at": now_iso,
        })
        result.update({"type": "avatar", "avatar_path": SPIN_AVATAR_SANTA})
    elif key in SPIN_FRAMES:
        fpath, ftitle = SPIN_FRAMES[key]
        await db.users.update_one({"_id": user["_id"]}, {"$addToSet": {"frames_unlocked": fpath}})
        oid = ObjectId()
        await db.reward_claims.insert_one({
            "_id": oid, "id": str(oid), "user_id": uid,
            "user_name": user_name(user), "user_email": user.get("email", ""),
            "product_id": f"spin_{key}", "product_title": f"{ftitle} (roată, MITIC)",
            "cost": 0, "kind": "frame_unlock", "status": "fulfilled",
            "frame_path": fpath, "created_at": now_iso, "fulfilled_at": now_iso,
        })
        result.update({"type": "frame", "frame_path": fpath, "frame_title": ftitle})

    await db.spin_history.insert_one({
        "user_id": uid, "key": key, "result": result.get("type"),
        "points": result.get("points", 0), "voucher_code": result.get("voucher_code"),
        "created_at": now_iso,
    })
    fresh = await find_user_by_id(uid) or updated
    return {
        "ok": True,
        "segment_index": seg_index,
        "result": result,
        "spins": int(fresh.get("spins", 0)),
        "points": int(fresh.get("points", 0)),
    }


class GrantSpins(BaseModel):
    count: int = Field(ge=1, le=1000)


@api_router.post("/admin/users/{uid}/spins")
async def admin_grant_spins(uid: str, data: GrantSpins, admin: dict = Depends(require_admin)):
    target = await find_user_by_id(uid)
    if not target:
        raise HTTPException(status_code=404, detail="Utilizator inexistent")
    after = await _inc_balance(target, "spins", int(data.count), source="admin_grant",
                               product=f"Keys granted by admin {admin.get('email', '')}", quantity=int(data.count))
    return {"ok": True, "spins": int(after or 0)}


@api_router.post("/admin/spins/grant-all")
async def admin_grant_spins_all(data: GrantSpins, admin: dict = Depends(require_admin)):
    res = await db.users.update_many({}, {"$inc": {"spins": int(data.count)}})
    await _audit_safe(user=admin, action="key_credit", asset="KEY", delta=int(data.count), balance_after=None,
                      source="admin_grant_all", product=f"{int(data.count)} key(s) granted to ALL users ({res.modified_count})",
                      quantity=int(data.count), details={"users_updated": res.modified_count})
    return {"ok": True, "updated": res.modified_count}


class SpinConfig(BaseModel):
    weights: dict


@api_router.get("/admin/spin-config")
async def admin_get_spin_config(admin: dict = Depends(require_admin)):
    w = await _get_spin_weights()
    return {"weights": w, "labels": SPIN_LABELS, "order": list(SPIN_DEFAULT_WEIGHTS.keys())}


@api_router.post("/admin/spin-config")
async def admin_set_spin_config(data: SpinConfig, admin: dict = Depends(require_admin)):
    clean = {k: max(0, int(data.weights.get(k, SPIN_DEFAULT_WEIGHTS[k]))) for k in SPIN_DEFAULT_WEIGHTS}
    if sum(clean.values()) <= 0:
        raise HTTPException(status_code=400, detail="Cel puțin un premiu trebuie să aibă șansă > 0")
    await db.settings.update_one({"_id": "spin_config"}, {"$set": {"weights": clean}}, upsert=True)
    return {"ok": True, "weights": clean}


# ---------- Admin: vouchers + reward claims ----------
class VoucherCreate(BaseModel):
    type: str                       # "plus" | "points" | "keys"
    points: Optional[int] = 0
    keys: Optional[int] = 0
    scope: str = "universal"        # "universal" | "specific"
    target_email: Optional[str] = None
    max_uses: Optional[int] = None  # universal only; None = unlimited
    note: Optional[str] = ""


@api_router.post("/admin/vouchers")
async def admin_create_voucher(data: VoucherCreate, admin: dict = Depends(require_admin)):
    if data.type not in ("plus", "points", "keys"):
        raise HTTPException(status_code=400, detail="Tip invalid (plus / points / keys)")
    if data.type == "points" and int(data.points or 0) <= 0:
        raise HTTPException(status_code=400, detail="Setează un număr de NIX > 0")
    if data.type == "keys" and int(data.keys or 0) <= 0:
        raise HTTPException(status_code=400, detail="Setează un număr de chei > 0")
    if data.scope not in ("universal", "specific"):
        raise HTTPException(status_code=400, detail="Scop invalid")
    target_uid = None
    if data.scope == "specific":
        if not data.target_email:
            raise HTTPException(status_code=400, detail="Introdu emailul utilizatorului pentru un cod specific")
        tu = await db.users.find_one({"email": data.target_email.strip().lower()})
        if not tu:
            raise HTTPException(status_code=400, detail="Nu există niciun utilizator cu acest email")
        target_uid = uid_of(tu)
    code = await _new_unique_voucher_code()
    doc = {
        "code": code, "type": data.type,
        "points": int(data.points or 0) if data.type == "points" else 0,
        "keys": int(data.keys or 0) if data.type == "keys" else 0,
        "scope": data.scope, "target_user_id": target_uid,
        "target_email": data.target_email.strip().lower() if (data.scope == "specific" and data.target_email) else None,
        "max_uses": (None if data.scope == "specific" else data.max_uses),
        "used_count": 0, "active": True, "note": data.note or "", "source": "admin",
        "created_by": uid_of(admin), "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.vouchers.insert_one(doc)
    doc.pop("_id", None)
    return {"ok": True, "voucher": doc}


@api_router.get("/admin/vouchers")
async def admin_list_vouchers(admin: dict = Depends(require_admin)):
    docs = await db.vouchers.find({}).sort("created_at", -1).to_list(500)
    codes = [d.get("code") for d in docs]
    by_code = {}
    async for r in db.voucher_redemptions.find(
        {"code": {"$in": codes}}, {"_id": 0, "code": 1, "user_id": 1, "user_name": 1, "user_email": 1, "redeemed_at": 1}
    ).sort("redeemed_at", -1):
        by_code.setdefault(r["code"], []).append({k: r.get(k) for k in ("user_id", "user_name", "user_email", "redeemed_at")})
    for d in docs:
        d.pop("_id", None)
        d["redemptions"] = by_code.get(d.get("code"), [])
    return docs


@api_router.post("/admin/vouchers/{code}/toggle")
async def admin_toggle_voucher(code: str, admin: dict = Depends(require_admin)):
    v = await db.vouchers.find_one({"code": code.strip().upper()})
    if not v:
        raise HTTPException(status_code=404, detail="Cod inexistent")
    new_active = not v.get("active", True)
    await db.vouchers.update_one({"_id": v["_id"]}, {"$set": {"active": new_active}})
    return {"ok": True, "active": new_active}


@api_router.get("/admin/reward-claims")
async def admin_list_claims(admin: dict = Depends(require_admin)):
    docs = await db.reward_claims.find({}).sort("created_at", -1).to_list(500)
    for d in docs:
        d.pop("_id", None)
    return docs


class ClaimStatus(BaseModel):
    status: str  # "processing" | "fulfilled" | "canceled"


@api_router.post("/admin/reward-claims/{claim_id}/status")
async def admin_update_claim(claim_id: str, body: ClaimStatus, admin: dict = Depends(require_admin)):
    if body.status not in ("processing", "fulfilled", "canceled"):
        raise HTTPException(status_code=400, detail="Status invalid")
    upd = {"status": body.status}
    if body.status == "fulfilled":
        upd["fulfilled_at"] = datetime.now(timezone.utc).isoformat()
    res = await db.reward_claims.update_one({"id": claim_id}, {"$set": upd})
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Cerere inexistentă")
    return {"ok": True, "status": body.status}




# ---------- shows routes ----------
@api_router.get("/shows")
async def get_shows(category: Optional[str] = None, q: Optional[str] = None, full: bool = False):
    query = {}
    if category:
        query["category"] = category
    if q:
        query["title"] = {"$regex": q, "$options": "i"}
    if full:
        docs = await db.shows.find(query).to_list(500)
    else:
        # light payload for lists/cards: drop heavy embedded episodes, keep a count
        docs = await db.shows.aggregate([
            {"$match": query},
            {"$addFields": {"episode_count": {"$size": {"$ifNull": ["$episodes", []]}}}},
            {"$project": {"episodes": 0}},
        ]).to_list(500)
    shows = [serialize_show(s) for s in docs]
    shows.sort(key=lambda s: (s.get("order", 9999), s.get("created_at", "")))
    return shows


@api_router.get("/shows/{show_id}")
async def get_show(show_id: str):
    show = await db.shows.find_one({"_id": ObjectId(show_id)})
    if not show:
        raise HTTPException(status_code=404, detail="Desen inexistent")
    return serialize_show(show)


@api_router.post("/admin/shows")
async def create_show(data: ShowInput, admin: dict = Depends(require_admin)):
    doc = data.model_dump()
    doc["created_at"] = datetime.now(timezone.utc).isoformat()
    res = await db.shows.insert_one(doc)
    doc["_id"] = res.inserted_id
    asyncio.create_task(_probe_show_durations_bg(str(res.inserted_id)))
    return serialize_show(doc)


# ---------- Live TV: random continuous playback of the whole library ----------
# Flattened lightweight episode index is cached in-memory with a TTL so the heavy
# aggregation runs at most once per interval and never slows down /shows or /watch.
import time as _time
import random as _random

_LIVE_CACHE = {"at": 0.0, "items": []}
_LIVE_TTL_SECONDS = 300  # rebuild index at most once every 5 minutes


async def _build_live_index():
    pipeline = [
        {"$unwind": "$episodes"},
        {"$match": {"episodes.video_url": {"$nin": [None, ""]}}},
        {"$project": {
            "_id": 0,
            "show_id": {"$toString": "$_id"},
            "show_title": "$title",
            "channel": "$channel",
            "thumbnail": "$thumbnail",
            "episode_number": "$episodes.number",
            "episode_title": "$episodes.title",
            "video_url": "$episodes.video_url",
            "duration": "$episodes.duration",
        }},
    ]
    return await db.shows.aggregate(pipeline, allowDiskUse=True).to_list(200000)


@api_router.get("/live/playlist")
async def live_playlist(count: int = 60, user: dict = Depends(get_current_user)):
    now = _time.time()
    if now - _LIVE_CACHE["at"] > _LIVE_TTL_SECONDS or not _LIVE_CACHE["items"]:
        _LIVE_CACHE["items"] = await _build_live_index()
        _LIVE_CACHE["at"] = now
    items = _LIVE_CACHE["items"]
    if not items:
        return {"items": [], "total": 0}
    count = max(1, min(int(count), 200))
    sample = _random.sample(items, min(count, len(items)))
    return {"items": sample, "total": len(items)}


# ---------- Live TV: SYNCHRONIZED broadcast (same stream for everyone) ----------
# A deterministic schedule (fixed shuffled order + per-item duration) is derived from
# a persisted {epoch, seed}. Any client computes the same "now playing" + offset from
# the server clock, so every viewer sees the exact same episode at the same second.
import bisect as _bisect

# One synchronized schedule PER CHANNEL (keyed by channel name; ALL_CHANNEL_KEY = mixed "General").
ALL_CHANNEL_KEY = "__all__"
HALLOWEEN_CHANNEL_KEY = "halloween"
HALLOWEEN_LAUNCH_DATE = "30 Octombrie"
_LIVE_SCHED_BY_CH = {}    # channel_key -> {epoch, seed, n, items, cum, total, dver}
_LIVE_SCHED_MAX_AGE = 24 * 3600  # rotate the shuffle once a day
_LIVE_DUR = {}            # measured real durations: "show_id:ep" -> seconds
_LIVE_DUR_LOADED = False  # loaded the durations from DB into memory yet?
_LIVE_DUR_VER = 0         # bumped whenever a new real duration is recorded
LIVE_MIN_DURATION = 120   # a real episode is never shorter than this; guards against corruption


def _dur_to_seconds(s) -> int:
    if not s:
        return 1320
    txt = str(s).strip().lower()
    if ":" in txt:
        parts = txt.split(":")
        try:
            nums = [int(p) for p in parts]
            if len(nums) == 3:
                return nums[0] * 3600 + nums[1] * 60 + nums[2]
            if len(nums) == 2:
                return nums[0] * 60 + nums[1]
        except ValueError:
            pass
    m = re.search(r"(\d+)", txt)
    if not m:
        return 1320
    val = int(m.group(1))
    if "h" in txt:
        return val * 3600
    return val * 60  # "22 min" / bare number -> minutes


async def _ensure_live_schedule(channel: Optional[str] = None):
    global _LIVE_DUR_LOADED
    now = _time.time()
    doc = await db.settings.find_one({"key": "live_schedule"})
    if not doc or (now - doc.get("epoch", 0)) > _LIVE_SCHED_MAX_AGE:
        doc = {"key": "live_schedule", "epoch": now, "seed": secrets.randbelow(1_000_000_000)}
        await db.settings.update_one({"key": "live_schedule"}, {"$set": doc}, upsert=True)
    epoch = doc["epoch"]
    seed = doc["seed"]
    # keep the flat index fresh
    if now - _LIVE_CACHE["at"] > _LIVE_TTL_SECONDS or not _LIVE_CACHE["items"]:
        _LIVE_CACHE["items"] = await _build_live_index()
        _LIVE_CACHE["at"] = now
    idx_items = _LIVE_CACHE["items"]
    # load measured real durations from DB once (ignore/purge implausibly short values —
    # a real episode is never a few seconds long; those corrupt the broadcast into rapid jumps)
    if not _LIVE_DUR_LOADED:
        try:
            await db.live_durations.delete_many({"seconds": {"$lt": LIVE_MIN_DURATION}})
        except Exception:
            pass
        async for d in db.live_durations.find({}):
            s = d.get("seconds")
            if s and s >= LIVE_MIN_DURATION:
                _LIVE_DUR[d["_id"]] = s
        _LIVE_DUR_LOADED = True
    # per-channel filtered timeline ("General" = all channels mixed)
    ch_key = (channel or "").strip() or ALL_CHANNEL_KEY
    if ch_key == ALL_CHANNEL_KEY:
        ch_items = idx_items
    else:
        ch_items = [it for it in idx_items if (it.get("channel") or "").strip() == ch_key]
    sched = _LIVE_SCHED_BY_CH.get(ch_key)
    # (re)build the in-memory schedule deterministically from the persisted seed.
    # The timeline is FROZEN during a broadcast (rebuild only on rotation/restart/library change),
    # NOT on every duration report — otherwise offsets shift and playback jumps mid-episode.
    if (sched is None or sched["seed"] != seed or sched["epoch"] != epoch
            or sched["n"] != len(ch_items) or not sched["items"]):
        order = list(ch_items)
        _random.Random(seed).shuffle(order)
        items, cum, t = [], [], 0
        for it in order:
            key = f"{it.get('show_id')}:{it.get('episode_number')}"
            real = _LIVE_DUR.get(key)
            d = real if (real and real >= LIVE_MIN_DURATION) else _dur_to_seconds(it.get("duration"))
            d = max(LIVE_MIN_DURATION, min(int(round(d)), 7200))
            item = dict(it)
            item["duration_seconds"] = d
            items.append(item)
            cum.append(t)
            t += d
        sched = {"seed": seed, "epoch": epoch, "n": len(ch_items),
                 "dver": _LIVE_DUR_VER, "items": items, "cum": cum, "total": max(1, t)}
        _LIVE_SCHED_BY_CH[ch_key] = sched
    return epoch, sched


def _slim_sched_item(x: dict) -> dict:
    return {k: x.get(k) for k in ("show_id", "show_title", "channel", "thumbnail",
                                  "episode_number", "episode_title", "duration_seconds")}


@api_router.get("/live/channels")
async def live_channels(user: dict = Depends(get_current_user)):
    now = _time.time()
    if now - _LIVE_CACHE["at"] > _LIVE_TTL_SECONDS or not _LIVE_CACHE["items"]:
        _LIVE_CACHE["items"] = await _build_live_index()
        _LIVE_CACHE["at"] = now
    items = _LIVE_CACHE["items"]
    counts = {}
    for it in items:
        ch = (it.get("channel") or "").strip()
        if ch:
            counts[ch] = counts.get(ch, 0) + 1
    names = sorted(counts.keys(), key=lambda s: s.lower())
    channels = [{"key": ALL_CHANNEL_KEY, "name": "General",
                 "label": "Canalul 01 · General", "count": len(items)}]
    for i, ch in enumerate(names):
        channels.append({"key": ch, "name": ch,
                         "label": f"Canalul {i + 2:02d} · {ch}", "count": counts[ch]})
    return {"channels": channels}


@api_router.get("/live/now")
async def live_now(channel: Optional[str] = None, user: dict = Depends(get_current_user)):
    if (channel or "").strip() == HALLOWEEN_CHANNEL_KEY:
        return {"current": None, "next": [], "prev": None, "index": 0, "offset": 0,
                "coming_soon": True, "launch_date": HALLOWEEN_LAUNCH_DATE}
    epoch, sched = await _ensure_live_schedule(channel)
    items, cum, total = sched["items"], sched["cum"], sched["total"]
    if not items:
        return {"current": None, "next": [], "prev": None, "index": 0, "offset": 0}
    now = _time.time()
    pos = (now - epoch) % total
    i = _bisect.bisect_right(cum, pos) - 1
    if i < 0:
        i = 0
    offset = pos - cum[i]
    n = len(items)
    current = _slim_sched_item(items[i])
    current["video_url"] = items[i]["video_url"]
    return {
        "server_time": now,
        "index": i,
        "offset": round(offset, 2),
        "current": current,
        "prev": _slim_sched_item(items[(i - 1) % n]),
        "next": [_slim_sched_item(items[(i + k) % n]) for k in range(1, 5)],
        "total_items": n,
    }


class LiveDurationReport(BaseModel):
    show_id: str
    episode_number: int
    duration: float  # measured real length in seconds


@api_router.post("/live/report_duration")
async def live_report_duration(body: LiveDurationReport, user: dict = Depends(get_current_user)):
    global _LIVE_DUR_VER
    secs = int(round(body.duration))
    if secs < LIVE_MIN_DURATION or secs > 7200:
        return {"ok": False, "reason": "out_of_range"}
    key = f"{body.show_id}:{body.episode_number}"
    # first report wins — keeps the timeline stable (applied at next rotation/restart)
    if key in _LIVE_DUR:
        return {"ok": True, "known": True}
    _LIVE_DUR[key] = secs
    _LIVE_DUR_VER += 1
    await db.live_durations.update_one(
        {"_id": key},
        {"$set": {"seconds": secs, "at": datetime.now(timezone.utc).isoformat()}},
        upsert=True,
    )
    return {"ok": True}


# ---------- Live TV: precalculate REAL durations via ffprobe (admin, background job) ----------
# Runs light (bounded concurrency, metadata-only reads) so it doesn't slow streaming/playback.
_LIVE_PRECALC = {
    "running": False, "total": 0, "done": 0, "updated": 0, "failed": 0,
    "skipped_short": 0, "started_at": None, "finished_at": None, "error": None,
}


def _probe_seconds_sync(path: str) -> float:
    """Return the real media duration in seconds (0.0 on failure)."""
    if not FFPROBE_BIN:
        return 0.0
    try:
        out = subprocess.run(
            [FFPROBE_BIN, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", path],
            capture_output=True, text=True, timeout=30,
        )
        val = (out.stdout or "").strip()
        return float(val) if val else 0.0
    except Exception:
        return 0.0


def _video_url_to_path(video_url: str):
    """Map an episode video_url (/media/<root>/<rel>) to a physical path under the matching root."""
    if not video_url:
        return None
    rel = unquote(str(video_url))
    m = re.search(r"/media/([^/]+)/(.*)$", rel)
    if not m:
        return None
    root_key, sub = m.group(1), m.group(2)
    base = _base_for_root(root_key)
    if not base:
        return None
    full = os.path.realpath(os.path.join(base, sub.lstrip("/")))
    if not (full == base or full.startswith(base + os.sep)):
        return None
    return full


async def _run_live_precalc():
    """Probe every episode's real duration with ffprobe and store it in `live_durations`."""
    global _LIVE_DUR_LOADED, _LIVE_DUR_VER
    from pymongo import UpdateOne
    try:
        items = await _build_live_index()
        _LIVE_PRECALC.update({"total": len(items), "done": 0, "updated": 0,
                              "failed": 0, "skipped_short": 0, "error": None})
        loop = asyncio.get_event_loop()
        sem = asyncio.Semaphore(4)  # keep it light so streaming isn't slowed
        batch = []

        async def flush():
            nonlocal batch
            if batch:
                try:
                    await db.live_durations.bulk_write(batch, ordered=False)
                except Exception:
                    pass
                batch = []

        async def one(it):
            key = f"{it.get('show_id')}:{it.get('episode_number')}"
            path = _video_url_to_path(it.get("video_url"))
            secs = 0.0
            async with sem:
                if path and os.path.isfile(path):
                    secs = await loop.run_in_executor(None, _probe_seconds_sync, path)
            _LIVE_PRECALC["done"] += 1
            if not secs:
                _LIVE_PRECALC["failed"] += 1
                return
            s = int(round(secs))
            if s < LIVE_MIN_DURATION:
                _LIVE_PRECALC["skipped_short"] += 1
                return
            _LIVE_DUR[key] = s
            batch.append(UpdateOne(
                {"_id": key},
                {"$set": {"seconds": s, "at": datetime.now(timezone.utc).isoformat(), "source": "ffprobe"}},
                upsert=True))
            _LIVE_PRECALC["updated"] += 1
            if len(batch) >= 200:
                await flush()

        CHUNK = 200
        for i in range(0, len(items), CHUNK):
            await asyncio.gather(*[one(it) for it in items[i:i + CHUNK]])
            await flush()
        await flush()

        # rebuild the broadcast schedule with the fresh real durations
        _LIVE_DUR_LOADED = True
        _LIVE_DUR_VER += 1
        _LIVE_SCHED_BY_CH.clear()
    except Exception as e:  # pragma: no cover
        _LIVE_PRECALC["error"] = str(e)
    finally:
        _LIVE_PRECALC["running"] = False
        _LIVE_PRECALC["finished_at"] = datetime.now(timezone.utc).isoformat()


@api_router.post("/admin/live/precalc-durations")
async def admin_live_precalc(admin: dict = Depends(require_admin)):
    if not FFPROBE_BIN:
        raise HTTPException(status_code=400, detail="ffprobe nu este instalat pe server. Instalează ffmpeg (include ffprobe) pe VPS.")
    if _LIVE_PRECALC["running"]:
        return {"ok": True, "already_running": True, "status": _LIVE_PRECALC}
    _LIVE_PRECALC.update({"running": True, "total": 0, "done": 0, "updated": 0,
                          "failed": 0, "skipped_short": 0, "error": None,
                          "started_at": datetime.now(timezone.utc).isoformat(),
                          "finished_at": None})
    asyncio.create_task(_run_live_precalc())
    return {"ok": True, "started": True, "status": _LIVE_PRECALC}


@api_router.get("/admin/live/precalc-durations/status")
async def admin_live_precalc_status(admin: dict = Depends(require_admin)):
    return _LIVE_PRECALC






# ---------- media library: stream video from VPS with Range (seek) support ----------
def _safe_media_path(root_key: str, file_path: str) -> str:
    """Resolve a request path safely under the given media root (anti path-traversal)."""
    base = _base_for_root(root_key)
    if not base:
        raise HTTPException(status_code=404, detail="Locație media necunoscută")
    rel = unquote(file_path).lstrip("/")
    full = os.path.realpath(os.path.join(base, rel))
    if not (full == base or full.startswith(base + os.sep)):
        raise HTTPException(status_code=403, detail="Acces interzis")
    return full


@api_router.get("/media/{root}/{file_path:path}")
async def serve_video(root: str, file_path: str, request: Request):
    full = _safe_media_path(root, file_path)
    if not os.path.isfile(full):
        raise HTTPException(status_code=404, detail="Fișier inexistent")
    file_size = os.path.getsize(full)
    ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
    range_header = request.headers.get("range") or request.headers.get("Range")

    if range_header:
        m = re.match(r"bytes=(\d+)-(\d*)", range_header.strip())
        if not m:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})
        start = int(m.group(1))
        end = int(m.group(2)) if m.group(2) else file_size - 1
        end = min(end, file_size - 1)
        if start > end or start >= file_size:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})
        length = end - start + 1

        def iter_range():
            with open(full, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(MEDIA_CHUNK_SIZE, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk

        headers = {
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
            "Content-Type": ctype,
            "Cache-Control": "public, max-age=3600",
        }
        return StreamingResponse(iter_range(), status_code=206, headers=headers)

    def iter_full():
        with open(full, "rb") as f:
            while True:
                chunk = f.read(MEDIA_CHUNK_SIZE)
                if not chunk:
                    break
                yield chunk

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(file_size),
        "Content-Type": ctype,
        "Cache-Control": "public, max-age=3600",
    }
    return StreamingResponse(iter_full(), headers=headers)


# ---------- admin: import episodes from a real VPS folder ----------
def _prettify_title(fname: str) -> str:
    name = os.path.splitext(fname)[0]
    # drop a trailing bracketed token, e.g. "... [WmJx123]"
    name = re.sub(r"\s*\[[^\]]*\]\s*$", "", name)
    name = re.sub(r"\s+", " ", name).strip()
    return name or fname


def _prettify_folder_name(name: str) -> str:
    n = name.replace("_", " ").replace("-", " ")
    n = re.sub(r"\s+", " ", n).strip()
    return n or name


def _natural_key(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


# ffprobe (duration detection) — best-effort, degrades gracefully if not installed
FFPROBE_BIN = shutil.which("ffprobe")


def _format_duration(seconds: float) -> str:
    if not seconds or seconds <= 0:
        return ""
    s = int(round(seconds))
    h, m, sec = s // 3600, (s % 3600) // 60, s % 60
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def _probe_duration_sync(path: str) -> str:
    if not FFPROBE_BIN:
        return ""
    try:
        out = subprocess.run(
            [FFPROBE_BIN, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", path],
            capture_output=True, text=True, timeout=25,
        )
        val = (out.stdout or "").strip()
        return _format_duration(float(val)) if val else ""
    except Exception:
        return ""


async def _probe_durations(paths: List[str]) -> dict:
    """Probe many files concurrently (bounded) via a thread pool."""
    if not FFPROBE_BIN or not paths:
        return {p: "" for p in paths}
    loop = asyncio.get_event_loop()
    sem = asyncio.Semaphore(6)

    async def one(p):
        async with sem:
            return p, await loop.run_in_executor(None, _probe_duration_sync, p)

    results = await asyncio.gather(*[one(p) for p in paths])
    return dict(results)


def _video_url_to_path(video_url: str) -> Optional[str]:
    """Reverse-map a stored `/media/<key>/<rel>` video_url back to an absolute filesystem
    path, used for background duration probing (kept out of the detect-preview endpoints
    so those stay instant and never hit a gateway timeout on large flat folders)."""
    m = re.match(r"^/media/([^/]+)/(.+)$", video_url or "")
    if not m:
        return None
    url_key, rel = m.group(1), m.group(2)
    base = dict(MEDIA_ROOTS).get(url_key)
    if not base:
        return None
    return os.path.join(os.path.realpath(base), rel.replace("/", os.sep))


async def _probe_show_durations_bg(show_id: str):
    """Fire-and-forget background task: probe real ffprobe durations for episodes still
    missing one and persist them. Runs AFTER the create/update response is already sent,
    so admin requests never block on slow/many ffprobe calls (root cause of the Cloudflare
    524 timeout on single-folder shows with many episodes and no season subfolders)."""
    if not FFPROBE_BIN:
        return
    try:
        show = await db.shows.find_one({"_id": ObjectId(show_id)})
        if not show:
            return
        episodes = show.get("episodes") or []
        path_by_url = {}
        for e in episodes:
            if e.get("duration") or not e.get("video_url"):
                continue
            p = _video_url_to_path(e["video_url"])
            if p and os.path.isfile(p):
                path_by_url[e["video_url"]] = p
        if not path_by_url:
            return
        durations = await _probe_durations(list(path_by_url.values()))
        changed = False
        for e in episodes:
            p = path_by_url.get(e.get("video_url"))
            if p and durations.get(p):
                e["duration"] = durations[p]
                changed = True
        if changed:
            await db.shows.update_one({"_id": ObjectId(show_id)}, {"$set": {"episodes": episodes}})
    except Exception as exc:
        logger.warning(f"background duration probe failed for show {show_id}: {exc}")


def _resolve_media_dir(raw: str):
    """Return (base, full_dir, url_key) resolving raw against any allowed media root.
    Absolute paths must live under one of MEDIA_ROOTS; relative paths default to VIDEO_DIR."""
    raw = (raw or "").strip()
    if not raw:
        raise HTTPException(status_code=400, detail="Introdu path-ul folderului")
    if os.path.isabs(raw):
        full = os.path.realpath(raw)
        for key, b in MEDIA_ROOTS:
            base = os.path.realpath(b)
            if full == base or full.startswith(base + os.sep):
                return base, full, key
        allowed = ", ".join(b for _, b in MEDIA_ROOTS)
        raise HTTPException(status_code=400, detail=f"Folderul trebuie să fie sub una din locațiile permise: {allowed}")
    base = os.path.realpath(VIDEO_DIR)
    full = os.path.realpath(os.path.join(base, raw))
    if not (full == base or full.startswith(base + os.sep)):
        raise HTTPException(status_code=400, detail=f"Folderul trebuie să fie sub {VIDEO_DIR}")
    return base, full, "videos"


def _list_video_files(directory: str) -> List[str]:
    return sorted(
        [e for e in os.listdir(directory)
         if os.path.isfile(os.path.join(directory, e))
         and os.path.splitext(e)[1].lower() in VIDEO_EXTENSIONS],
        key=_natural_key,
    )


def _list_subdirs(directory: str) -> List[str]:
    return sorted(
        [e for e in os.listdir(directory) if os.path.isdir(os.path.join(directory, e))],
        key=_natural_key,
    )


def _scan_show_folder(full_dir: str, base: str, url_key: str = "videos") -> List[dict]:
    """Scan a show folder. Direct .mp4 files -> no season. Subfolders -> each is a season
    (scanned one level deep). Episodes get a globally-unique `number` (routing id) plus a
    `season` label. Includes a temporary `_path` (absolute) for duration probing."""
    groups = []  # (season_label_or_None, [(fname, fpath)])
    direct = _list_video_files(full_dir)
    if direct:
        groups.append((None, [(f, os.path.join(full_dir, f)) for f in direct]))
    for sub in _list_subdirs(full_dir):
        sub_dir = os.path.join(full_dir, sub)
        sub_files = _list_video_files(sub_dir)
        if sub_files:
            groups.append((_prettify_folder_name(sub), [(f, os.path.join(sub_dir, f)) for f in sub_files]))

    episodes = []
    n = 0
    for season, files in groups:
        for fname, fpath in files:
            n += 1
            rel = os.path.relpath(fpath, base).replace(os.sep, "/")
            episodes.append({
                "number": n,
                "title": _prettify_title(fname),
                "video_url": f"/media/{url_key}/{rel}",
                "duration": "",
                "season": season,
                "_path": fpath,
            })
    return episodes


async def _finalize_episodes(episodes: List[dict], probe: bool = True) -> List[dict]:
    """Fill durations (best-effort) and strip internal `_path` field."""
    if probe:
        durations = await _probe_durations([e["_path"] for e in episodes if e.get("_path")])
        for e in episodes:
            e["duration"] = durations.get(e.get("_path"), "") or ""
    for e in episodes:
        e.pop("_path", None)
    return episodes


class ImportFolderInput(BaseModel):
    folder: str


class ImportSeasonInput(BaseModel):
    folder: str
    season_label: str


@api_router.post("/admin/import-season")
async def admin_import_season(data: ImportSeasonInput, admin: dict = Depends(require_admin)):
    """Scan a single season folder (flat video files, no further subfolder recursion) and
    tag every detected episode with the given `season_label`. Used by the multi-season
    import UI, where each season has its own explicit folder path."""
    base, full_dir, url_key = _resolve_media_dir(data.folder)
    if not os.path.isdir(full_dir):
        raise HTTPException(status_code=404, detail=f"Folder inexistent pe server: {full_dir}")

    label = (data.season_label or "").strip() or None
    episodes = []
    for i, fname in enumerate(_list_video_files(full_dir), start=1):
        fpath = os.path.join(full_dir, fname)
        rel = os.path.relpath(fpath, base).replace(os.sep, "/")
        episodes.append({
            "number": i,
            "title": _prettify_title(fname),
            "video_url": f"/media/{url_key}/{rel}",
            "duration": "",
            "season": label,
            "_path": fpath,
        })
    episodes = await _finalize_episodes(episodes, probe=False)
    return {"count": len(episodes), "episodes": episodes, "folder": full_dir}


@api_router.post("/admin/import-folder")
async def admin_import_folder(data: ImportFolderInput, admin: dict = Depends(require_admin)):
    """Scan a real folder under VIDEO_DIR (with season subfolders) and return detected
    episodes (non-destructive, no duration probing here — kept instant so large flat
    folders with many episodes never hit a gateway timeout). Admin previews, then saves via
    create/update endpoints, which probe real durations in the background afterwards."""
    base, full_dir, url_key = _resolve_media_dir(data.folder)
    if not os.path.isdir(full_dir):
        raise HTTPException(status_code=404, detail=f"Folder inexistent pe server: {full_dir}")

    episodes = _scan_show_folder(full_dir, base, url_key)
    episodes = await _finalize_episodes(episodes, probe=False)
    seasons = [s for s in dict.fromkeys([e["season"] for e in episodes if e["season"]])]
    return {"count": len(episodes), "episodes": episodes, "folder": full_dir, "seasons": seasons}


class ImportAllInput(BaseModel):
    folder: str  # parent directory; each subfolder becomes a show
    channel: Optional[str] = None
    category: Optional[str] = "Nesortate"
    probe_durations: bool = True


@api_router.post("/admin/import-all")
async def admin_import_all(data: ImportAllInput, admin: dict = Depends(require_admin)):
    """Scan a PARENT folder: every subfolder becomes a show (desen) with its episodes
    (season subfolders + durations). Skips subfolders that already exist as a show (by title)."""
    base, parent_dir, url_key = _resolve_media_dir(data.folder)
    if not os.path.isdir(parent_dir):
        raise HTTPException(status_code=404, detail=f"Folder inexistent pe server: {parent_dir}")

    subdirs = _list_subdirs(parent_dir)
    if not subdirs:
        raise HTTPException(status_code=400, detail="Folderul nu conține subfoldere (fiecare subfolder = un desen)")

    created, skipped = [], []
    total_files = 0
    for sub in subdirs:
        sub_dir = os.path.join(parent_dir, sub)
        episodes = _scan_show_folder(sub_dir, base, url_key)
        if not episodes:
            skipped.append({"folder": sub, "reason": "fără fișiere video"})
            continue
        title = _prettify_folder_name(sub)
        existing = await db.shows.find_one({"title": title})
        if existing:
            skipped.append({"folder": sub, "reason": "există deja", "title": title})
            continue
        episodes = await _finalize_episodes(episodes, probe=data.probe_durations)
        total_files += len(episodes)
        rel_parent = os.path.relpath(sub_dir, base).replace(os.sep, "/")
        doc = {
            "title": title,
            "description": "",
            "thumbnail": "",
            "banner": "",
            "category": data.category or "Nesortate",
            "channel": data.channel or "Cartoon Network",
            "year": "",
            "genres": [],
            "vps_path": f"/media/{url_key}/{rel_parent}",
            "episodes": episodes,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        await db.shows.insert_one(doc)
        created.append({"title": title, "episodes": len(episodes),
                        "seasons": [s for s in dict.fromkeys([e["season"] for e in episodes if e["season"]])]})

    return {
        "created_count": len(created),
        "skipped_count": len(skipped),
        "total_episodes": total_files,
        "created": created,
        "skipped": skipped,
    }




# ---------- favorites ----------
class ItemRef(BaseModel):
    show_id: str
    episode_number: int
    show_title: Optional[str] = ""
    episode_title: Optional[str] = ""
    thumbnail: Optional[str] = ""
    channel: Optional[str] = ""


def _item_key(show_id: str, ep: int) -> str:
    return f"{show_id}:{ep}"


@api_router.get("/favorites")
async def get_favorites(user: dict = Depends(get_current_user)):
    favs = await db.favorites.find({"user_id": uid_of(user)}).sort("added_at", -1).to_list(500)
    for f in favs:
        f["id"] = str(f.pop("_id"))
    return favs


@api_router.post("/favorites/toggle")
async def toggle_favorite(data: ItemRef, user: dict = Depends(get_current_user)):
    key = _item_key(data.show_id, data.episode_number)
    existing = await db.favorites.find_one({"user_id": uid_of(user), "key": key})
    if existing:
        await db.favorites.delete_one({"_id": existing["_id"]})
        return {"favorited": False}
    doc = data.model_dump()
    doc.update({
        "user_id": uid_of(user),
        "key": key,
        "added_at": datetime.now(timezone.utc).isoformat(),
    })
    await db.favorites.insert_one(doc)
    return {"favorited": True}


@api_router.delete("/favorites/{fav_id}")
async def delete_favorite(fav_id: str, user: dict = Depends(get_current_user)):
    """Șterge un favorit după id-ul lui (robust — merge chiar dacă desenul nu mai
    există pe server, ex. importuri vechi de pe alt VPS). Fallback pe `key`."""
    uid = uid_of(user)
    deleted = 0
    # 1) încearcă după ObjectId
    try:
        res = await db.favorites.delete_one({"_id": ObjectId(fav_id), "user_id": uid})
        deleted = res.deleted_count
    except Exception:
        deleted = 0
    # 2) fallback: după câmpul `key` (ex: "showid:0") sau `id` string legacy
    if not deleted:
        res = await db.favorites.delete_one({"user_id": uid, "$or": [{"key": fav_id}, {"id": fav_id}]})
        deleted = res.deleted_count
    return {"ok": True, "deleted": deleted}


# ---------- playlists ----------
class PlaylistCreate(BaseModel):
    name: str


@api_router.get("/playlists")
async def get_playlists(user: dict = Depends(get_current_user)):
    pls = await db.playlists.find({"user_id": uid_of(user)}).sort("created_at", -1).to_list(200)
    for p in pls:
        p["id"] = str(p.pop("_id"))
    return pls


@api_router.post("/playlists")
async def create_playlist(data: PlaylistCreate, user: dict = Depends(get_current_user)):
    if not user_is_plus(user):
        count = await db.playlists.count_documents({"user_id": uid_of(user)})
        if count >= 1:
            raise HTTPException(
                status_code=403,
                detail="Planul gratuit permite un singur playlist. Treci la Cartoonix PLUS pentru playlisturi nelimitate.",
            )
    doc = {
        "user_id": uid_of(user),
        "name": data.name,
        "items": [],
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    res = await db.playlists.insert_one(doc)
    doc["id"] = str(res.inserted_id)
    doc.pop("_id", None)
    return doc


@api_router.delete("/playlists/{pid}")
async def delete_playlist(pid: str, user: dict = Depends(get_current_user)):
    await db.playlists.delete_one({"_id": ObjectId(pid), "user_id": uid_of(user)})
    return {"ok": True}


@api_router.post("/playlists/{pid}/toggle")
async def toggle_playlist_item(pid: str, data: ItemRef, user: dict = Depends(get_current_user)):
    pl = await db.playlists.find_one({"_id": ObjectId(pid), "user_id": uid_of(user)})
    if not pl:
        raise HTTPException(status_code=404, detail="Playlist inexistent")
    key = _item_key(data.show_id, data.episode_number)
    items = pl.get("items", [])
    exists = any(i.get("key") == key for i in items)
    if exists:
        items = [i for i in items if i.get("key") != key]
        added = False
    else:
        item = data.model_dump()
        item["key"] = key
        items.append(item)
        added = True
    await db.playlists.update_one({"_id": pl["_id"]}, {"$set": {"items": items}})
    return {"added": added, "count": len(items)}


# ---------- downloads (PLUS only) ----------
@api_router.get("/download/{show_id}/{episode_number}")
async def get_download(show_id: str, episode_number: int, user: dict = Depends(get_current_user)):
    if not user_is_plus(user):
        raise HTTPException(status_code=403, detail="Descărcarea este disponibilă doar pentru membrii Cartoonix PLUS")
    show = await db.shows.find_one({"_id": ObjectId(show_id)})
    if not show:
        raise HTTPException(status_code=404, detail="Desen inexistent")
    if show.get("download_disabled"):
        raise HTTPException(status_code=403, detail="Descărcarea este dezactivată pentru acest desen")
    ep = next((e for e in show.get("episodes", []) if e["number"] == episode_number), None)
    if not ep:
        raise HTTPException(status_code=404, detail="Episod inexistent")
    return {"url": ep["video_url"], "filename": f"{show['title']} - Ep{episode_number}.mp4"}


# ---------- notifications ----------
@api_router.get("/notifications")
async def get_notifications(user: dict = Depends(get_current_user)):
    # broadcast notifications (no user_id / null) + notifications targeted to this user
    query = {"$or": [{"user_id": None}, {"user_id": uid_of(user)}]}
    notifs = await db.notifications.find(query).sort("created_at", -1).to_list(100)
    read_at = user.get("notifications_read_at", "")
    items = []
    for n in notifs:
        n["id"] = str(n.pop("_id"))
        n["read"] = bool(read_at and n.get("created_at", "") <= read_at)
        items.append(n)
    unread = sum(1 for n in items if not n["read"])
    return {"items": items, "unread": unread}


@api_router.post("/notifications/read-all")
async def read_all_notifications(user: dict = Depends(get_current_user)):
    await db.users.update_one(
        {"_id": user["_id"]},
        {"$set": {"notifications_read_at": datetime.now(timezone.utc).isoformat()}},
    )
    return {"ok": True}


# ---------- admin: announcements (broadcast) ----------
ANN_CATEGORIES = {"noutate", "eveniment", "update", "sistem", "concurs"}


class AnnouncementCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=5000)
    category: str = "noutate"
    image: Optional[str] = ""
    cta_label: Optional[str] = ""
    cta_link: Optional[str] = ""


@api_router.get("/admin/announcements")
async def admin_list_announcements(admin: dict = Depends(require_admin)):
    notifs = await db.notifications.find({"user_id": None}).sort("created_at", -1).to_list(200)
    items = []
    for n in notifs:
        n["id"] = str(n.pop("_id"))
        items.append(n)
    return {"items": items}


@api_router.post("/admin/announcements")
async def admin_create_announcement(data: AnnouncementCreate, admin: dict = Depends(require_admin)):
    cat = (data.category or "noutate").strip().lower()
    if cat not in ANN_CATEGORIES:
        cat = "noutate"
    doc = {
        "title": data.title.strip(),
        "body": (data.body or "").strip(),
        "category": cat,
        "image": (data.image or "").strip(),
        "cta_label": (data.cta_label or "").strip(),
        "cta_link": (data.cta_link or "").strip(),
        "user_id": None,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    res = await db.notifications.insert_one(doc)
    return {"id": str(res.inserted_id), **{k: v for k, v in doc.items() if k not in ("user_id", "_id")}}


@api_router.delete("/admin/announcements/{ann_id}")
async def admin_delete_announcement(ann_id: str, admin: dict = Depends(require_admin)):
    try:
        oid = ObjectId(ann_id)
    except Exception:
        raise HTTPException(status_code=400, detail="ID invalid")
    res = await db.notifications.delete_one({"_id": oid, "user_id": None})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Anunțul nu a fost găsit")
    return {"ok": True}


# ---------- chat ----------
class ChatInput(BaseModel):
    text: str = Field(min_length=1, max_length=120)
    room: str = "global"
    quote: Optional[dict] = None


ALLOWED_REACTIONS = {"👍", "❤️", "😂"}


def reaction_summary(reactions: dict, uid: str) -> dict:
    reactions = reactions or {}
    counts = {}
    for _u, emo in reactions.items():
        counts[emo] = counts.get(emo, 0) + 1
    return {"reaction_counts": counts, "my_reaction": reactions.get(uid)}


def serialize_msg(m: dict, uid: Optional[str] = None) -> dict:
    m = dict(m)
    m["id"] = str(m.pop("_id"))
    if m.get("deleted"):
        m["text"] = ""
    summ = reaction_summary(m.pop("reactions", None), uid)
    m["reaction_counts"] = summ["reaction_counts"]
    m["my_reaction"] = summ["my_reaction"]
    return m


async def maybe_send_bot_messages():
    """Lazy CartoonixTV bot: posts the next message when the interval has elapsed.
    Triggered on chat fetch; uses an atomic claim to avoid duplicate sends."""
    cfg = await db.settings.find_one({"key": "chat_bot"})
    if not cfg or not cfg.get("enabled"):
        return
    msgs = [m for m in (cfg.get("messages") or []) if str(m).strip()]
    if not msgs:
        return
    interval = max(1, int(cfg.get("interval_minutes", 30) or 30))
    now = datetime.now(timezone.utc)
    last = cfg.get("last_sent_at")
    if last:
        try:
            if (now - datetime.fromisoformat(last)).total_seconds() < interval * 60:
                return
        except Exception:
            pass
    # atomic claim: only proceed if last_sent_at is still what we read
    claim = await db.settings.find_one_and_update(
        {"key": "chat_bot", "last_sent_at": last},
        {"$set": {"last_sent_at": now.isoformat()}},
    )
    if not claim:
        return
    idx = int(cfg.get("next_index", 0)) % len(msgs)
    text = str(msgs[idx]).strip()
    target = cfg.get("room", "global")
    rooms = ["global", "plus"] if target == "both" else [target if target in ("global", "plus") else "global"]
    for r in rooms:
        await db.chat_messages.insert_one({
            "is_bot": True,
            "room": r,
            "text": text,
            "command": None,
            "name": "CartoonixTV",
            "deleted": False,
            "created_at": now.isoformat(),
        })
    await db.settings.update_one({"key": "chat_bot"}, {"$set": {"next_index": (idx + 1) % len(msgs)}})


CHAT_ONLINE_WINDOW = 45  # seconds a user is considered "on chat" after last chat heartbeat


def _chat_online_threshold() -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=CHAT_ONLINE_WINDOW)).isoformat()


async def _sender_meta(user_ids: List[str]) -> dict:
    """Return {user_id: {"count": int, "online": bool}} for given sender ids (best-effort)."""
    ids = [u for u in {u for u in user_ids if u}]
    if not ids:
        return {}
    counts = {}
    try:
        pipeline = [
            {"$match": {"user_id": {"$in": ids}, "is_bot": {"$ne": True}}},
            {"$group": {"_id": "$user_id", "c": {"$sum": 1}}},
        ]
        async for row in db.chat_messages.aggregate(pipeline):
            counts[row["_id"]] = row["c"]
    except Exception:
        pass
    online = set()
    thr = _chat_online_threshold()
    or_clauses = [{"id": {"$in": ids}}]
    oid_list = []
    for i in ids:
        try:
            oid_list.append(ObjectId(i))
        except Exception:
            pass
    if oid_list:
        or_clauses.append({"_id": {"$in": oid_list}})
    try:
        users = await db.users.find({"$or": or_clauses}, {"id": 1, "chat_last_seen": 1, "points": 1, "role": 1, "subscription": 1, "plus": 1}).to_list(1000)
        donors = set()
        roles = {}
        plus_set = set()
        for u in users:
            key = u.get("id") or str(u.get("_id", ""))
            if u.get("chat_last_seen") and str(u["chat_last_seen"]) >= thr:
                online.add(key)
            try:
                if int(u.get("points", 0) or 0) > 0:
                    donors.add(key)
            except (TypeError, ValueError):
                pass
            roles[key] = u.get("role", "user") or "user"
            if user_is_plus(u):
                plus_set.add(key)
    except Exception:
        pass
    return {i: {"count": counts.get(i, 0), "online": i in online, "donor": i in donors,
                "role": roles.get(i, "user"), "plus": i in plus_set} for i in ids}


async def _enrich_messages(msgs: List[dict]) -> List[dict]:
    meta = await _sender_meta([m.get("user_id") for m in msgs if not m.get("is_bot")])
    for m in msgs:
        info = meta.get(m.get("user_id"))
        m["sender_msg_count"] = info["count"] if info else 0
        m["sender_online"] = info["online"] if info else False
        if info is not None:
            m["donor"] = info["donor"]
            m["role"] = info["role"]
            m["plus"] = info["plus"]
    return msgs


@api_router.get("/chat")
async def get_chat(room: str = "global", after: Optional[str] = None, before: Optional[str] = None,
                   limit: int = 50, user: dict = Depends(get_current_user)):
    if room not in ("global", "plus"):
        room = "global"
    if room == "plus" and not user_is_plus(user):
        raise HTTPException(status_code=403, detail="Camera PLUS este doar pentru membrii Cartoonix PLUS")
    try:
        await maybe_send_bot_messages()
    except Exception as e:
        logger.warning(f"bot send failed: {e}")
    query = {"room": room}
    _uid = uid_of(user)
    if after:
        # incremental poll: everything newer than `after`
        query["created_at"] = {"$gt": after}
        msgs = await db.chat_messages.find(query).sort("created_at", 1).limit(200).to_list(200)
        return {"messages": await _enrich_messages([serialize_msg(m, _uid) for m in msgs]), "has_more": False}
    # historical page (initial = last `limit`, or older via `before`)
    lim = max(1, min(int(limit or 50), 100))
    if before:
        query["created_at"] = {"$lt": before}
    msgs = await db.chat_messages.find(query).sort("created_at", -1).limit(lim + 1).to_list(lim + 1)
    has_more = len(msgs) > lim
    msgs = msgs[:lim]
    msgs.reverse()
    return {"messages": await _enrich_messages([serialize_msg(m, _uid) for m in msgs]), "has_more": has_more}


class ReactInput(BaseModel):
    emoji: str


def _chat_msg_query(msg_id: str) -> dict:
    clauses = [{"id": msg_id}]
    try:
        clauses.append({"_id": ObjectId(msg_id)})
    except Exception:
        pass
    return {"$or": clauses}


@api_router.post("/chat/{msg_id}/react")
async def react_chat(msg_id: str, data: ReactInput, user: dict = Depends(get_current_user)):
    if data.emoji not in ALLOWED_REACTIONS:
        raise HTTPException(status_code=400, detail="Reacție invalidă")
    doc = await db.chat_messages.find_one(_chat_msg_query(msg_id))
    if not doc or doc.get("deleted"):
        raise HTTPException(status_code=404, detail="Mesaj inexistent")
    uid = uid_of(user)
    reactions = dict(doc.get("reactions") or {})
    if reactions.get(uid) == data.emoji:
        reactions.pop(uid, None)  # toggle off
    else:
        reactions[uid] = data.emoji  # single reaction per user
    await db.chat_messages.update_one({"_id": doc["_id"]}, {"$set": {"reactions": reactions}})
    return reaction_summary(reactions, uid)


class ReactionSyncInput(BaseModel):
    ids: List[str]


@api_router.post("/chat/reactions")
async def sync_reactions(data: ReactionSyncInput, user: dict = Depends(get_current_user)):
    uid = uid_of(user)
    ids = data.ids[:300]
    clauses = [{"id": i} for i in ids]
    for i in ids:
        try:
            clauses.append({"_id": ObjectId(i)})
        except Exception:
            pass
    if not clauses:
        return {}
    docs = await db.chat_messages.find({"$or": clauses}).to_list(500)
    result = {}
    for d in docs:
        did = d.get("id") or str(d["_id"])
        result[did] = reaction_summary(d.get("reactions"), uid)
    return result


_chat_stats_cache = {"data": None, "ts": 0.0}
_chat_board_cache = {"data": None, "ts": 0.0}
CHAT_STATS_TTL = 30.0   # seconds
CHAT_BOARD_TTL = 45.0   # seconds


def _now_ts() -> float:
    return datetime.now(timezone.utc).timestamp()


async def _global_chat_stats() -> dict:
    """Heavy, user-agnostic chat stats, cached across all users to protect the DB."""
    if _chat_stats_cache["data"] is not None and (_now_ts() - _chat_stats_cache["ts"]) < CHAT_STATS_TTL:
        return _chat_stats_cache["data"]
    now = datetime.now(timezone.utc)
    chat_thr = _chat_online_threshold()
    plat_thr = (now - timedelta(seconds=60)).isoformat()
    day_ago = (now - timedelta(hours=24)).isoformat()
    online_chat = await db.users.count_documents({"chat_last_seen": {"$gte": chat_thr}})
    online_platform = await db.users.count_documents({"$or": [
        {"last_active": {"$gte": plat_thr}}, {"last_seen": {"$gte": plat_thr}},
    ]})
    messages_today = await db.chat_messages.count_documents({"created_at": {"$gte": day_ago}, "is_bot": {"$ne": True}})
    general_total = await db.chat_messages.count_documents({"room": "global", "is_bot": {"$ne": True}})
    plus_total = await db.chat_messages.count_documents({"room": "plus", "is_bot": {"$ne": True}})
    top_talker = None
    async for row in db.chat_messages.aggregate([
        {"$match": {"is_bot": {"$ne": True}, "user_id": {"$ne": None}}},
        {"$group": {"_id": "$user_id", "c": {"$sum": 1}}},
        {"$sort": {"c": -1}}, {"$limit": 1},
    ]):
        u = await find_user_by_id(row["_id"])
        top_talker = {
            "name": (user_name(u) if u else "") or "Anonim",
            "avatar": user_avatar(u) if u else "",
            "plus": user_is_plus(u) if u else False,
            "count": row["c"],
        }
    data = {
        "online_chat": online_chat,
        "online_platform": online_platform,
        "messages_today": messages_today,
        "general_total": general_total,
        "plus_total": plus_total,
        "top_talker": top_talker,
    }
    _chat_stats_cache["data"] = data
    _chat_stats_cache["ts"] = _now_ts()
    return data


@api_router.post("/chat/heartbeat")
async def chat_heartbeat(user: dict = Depends(get_current_user)):
    now = datetime.now(timezone.utc).isoformat()
    await db.users.update_one({"_id": user["_id"]}, {"$set": {"chat_last_seen": now, "last_active": now}})
    return {"ok": True}


@api_router.get("/chat/stats")
async def chat_stats(user: dict = Depends(get_current_user)):
    g = await _global_chat_stats()
    my_count = await db.chat_messages.count_documents({"user_id": uid_of(user), "is_bot": {"$ne": True}})
    return {**g, "my_count": my_count}


@api_router.get("/chat/leaderboard")
async def chat_leaderboard(user: dict = Depends(get_current_user)):
    if _chat_board_cache["data"] is not None and (_now_ts() - _chat_board_cache["ts"]) < CHAT_BOARD_TTL:
        return _chat_board_cache["data"]
    thr = _chat_online_threshold()
    rows = []
    async for row in db.chat_messages.aggregate([
        {"$match": {"is_bot": {"$ne": True}, "user_id": {"$ne": None}}},
        {"$group": {"_id": "$user_id", "c": {"$sum": 1}}},
        {"$sort": {"c": -1}}, {"$limit": 30},
    ]):
        rows.append(row)
    result = []
    for row in rows:
        u = await find_user_by_id(row["_id"])
        # Admins never appear in the chat top.
        if u and str(u.get("role", "user")).lower() == "admin":
            continue
        online = bool(u and u.get("chat_last_seen") and str(u["chat_last_seen"]) >= thr)
        result.append({
            "rank": len(result) + 1,
            "id": row["_id"],
            "name": (user_name(u) if u else "") or "Anonim",
            "avatar": user_avatar(u) if u else "",
            "plus": user_is_plus(u) if u else False,
            "role": (u.get("role") if u else "user") or "user",
            "count": row["c"],
            "online": online,
        })
        if len(result) >= 10:
            break
    payload = {"top": result}
    _chat_board_cache["data"] = payload
    _chat_board_cache["ts"] = _now_ts()
    return payload


class PinInput(BaseModel):
    msg_id: str


@api_router.post("/admin/chat/pin")
async def admin_pin_message(data: PinInput, admin: dict = Depends(require_admin)):
    doc = await db.chat_messages.find_one(_chat_msg_query(data.msg_id))
    if not doc:
        raise HTTPException(status_code=404, detail="Mesaj inexistent")
    await db.chat_messages.update_one(
        {"_id": doc["_id"]},
        {"$set": {"pinned": True, "pinned_at": datetime.now(timezone.utc).isoformat()}},
    )
    return {"ok": True}


@api_router.post("/admin/chat/unpin")
async def admin_unpin_message(data: PinInput, admin: dict = Depends(require_admin)):
    doc = await db.chat_messages.find_one(_chat_msg_query(data.msg_id))
    if doc:
        await db.chat_messages.update_one({"_id": doc["_id"]}, {"$set": {"pinned": False}})
    return {"ok": True}


@api_router.get("/chat/pinned")
async def get_pinned(room: str = "global", user: dict = Depends(get_current_user)):
    if room not in ("global", "plus"):
        room = "global"
    if room == "plus" and not user_is_plus(user):
        return {"pinned": []}
    docs = await db.chat_messages.find(
        {"room": room, "pinned": True, "deleted": {"$ne": True}}
    ).sort("pinned_at", -1).limit(5).to_list(5)
    return {"pinned": [serialize_msg(m, uid_of(user)) for m in docs]}


ADMIN_CHAT_COMMANDS = {"important", "announce", "warn", "success", "info"}
CHAT_COOLDOWN_SECONDS = 10


@api_router.post("/chat")
async def post_chat(data: ChatInput, user: dict = Depends(get_current_user)):
  try:
    room = data.room if data.room in ("global", "plus") else "global"
    if room == "plus" and not user_is_plus(user):
        raise HTTPException(status_code=403, detail="Camera PLUS este doar pentru membrii Cartoonix PLUS")

    # muted users (non-admin) cannot post
    if user.get("role") != "admin" and user_is_muted(user):
        _, until = mute_remaining(user)
        detail = "Ai fost redus la tăcere de un moderator și nu poți trimite mesaje."
        raise HTTPException(status_code=403, detail=detail)

    # rate limit: 10s cooldown between messages (non-admin)
    if user.get("role") != "admin":
        last = await db.chat_messages.find_one({"user_id": uid_of(user)}, sort=[("created_at", -1)])
        if last and last.get("created_at"):
            try:
                last_dt = datetime.fromisoformat(str(last["created_at"]))
                if last_dt.tzinfo is None:
                    last_dt = last_dt.replace(tzinfo=timezone.utc)
                elapsed = (datetime.now(timezone.utc) - last_dt).total_seconds()
                if elapsed < CHAT_COOLDOWN_SECONDS:
                    wait = max(1, int(CHAT_COOLDOWN_SECONDS - elapsed) + 1)
                    raise HTTPException(status_code=429, detail=f"Așteaptă {wait}s înainte de a trimite alt mesaj.")
            except HTTPException:
                raise
            except Exception:
                pass

    raw = data.text.strip()
    command = None
    text = raw

    # Admin-only chat commands: /important <text>, /announce <text>, /warn <text>, etc.
    if raw.startswith("/") and user.get("role") == "admin":
        parts = raw.split(None, 1)
        cmd = parts[0][1:].lower().strip()
        body = parts[1].strip() if len(parts) > 1 else ""
        if cmd in ADMIN_CHAT_COMMANDS and body:
            command = cmd
            text = body

    # optional quote/reply (only name + text kept)
    quote = None
    if isinstance(data.quote, dict):
        qn = str(data.quote.get("name") or "").strip()[:60]
        qt = str(data.quote.get("text") or "").strip()[:200]
        if qn and qt:
            quote = {"name": qn, "text": qt}

    doc = {
        "user_id": uid_of(user),
        "name": user_name(user) or "Anonim",
        "avatar": user_avatar(user),
        "avatar_frame": user.get("avatar_frame"),
        "plus": user_is_plus(user),
        "donor": user_is_donor(user),
        "role": user.get("role", "user"),
        "room": room,
        "text": text,
        "command": command,
        "quote": quote,
        "is_bot": False,
        "deleted": False,
        "chat_style": sanitize_chat_style(user.get("chat_style")) if user_is_plus(user) else None,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    oid = ObjectId()
    doc["_id"] = oid
    doc["id"] = str(oid)  # set BEFORE insert to satisfy any legacy unique `id` index
    await db.chat_messages.insert_one(doc)
    doc.pop("_id", None)
    meta = await _sender_meta([doc["user_id"]])
    info = meta.get(doc["user_id"])
    doc["sender_msg_count"] = info["count"] if info else 1
    doc["sender_online"] = True  # you just posted
    doc["reaction_counts"] = {}
    doc["my_reaction"] = None
    return doc
  except HTTPException:
    raise
  except Exception as e:
    import traceback
    logger.error(f"[POST /chat] 500 for user={user.get('email')} id={user.get('id')}: {e}\n{traceback.format_exc()}")
    raise HTTPException(status_code=500, detail="Nu s-a putut trimite mesajul. Încearcă din nou.")


# ---------- suggestions ----------
class SuggestionInput(BaseModel):
    text: str = Field(min_length=3, max_length=1000)


async def _last_suggestion(user_id: str):
    return await db.suggestions.find_one({"user_id": user_id}, sort=[("created_at", -1)])


@api_router.get("/suggestions/can")
async def can_suggest(user: dict = Depends(get_current_user)):
    last = await _last_suggestion(uid_of(user))
    if not last:
        return {"can": True, "next_at": None}
    last_dt = datetime.fromisoformat(last["created_at"])
    next_dt = last_dt + timedelta(hours=24)
    now = datetime.now(timezone.utc)
    return {"can": now >= next_dt, "next_at": next_dt.isoformat()}


@api_router.post("/suggestions")
async def create_suggestion(data: SuggestionInput, user: dict = Depends(get_current_user)):
    last = await _last_suggestion(uid_of(user))
    if last:
        last_dt = datetime.fromisoformat(last["created_at"])
        if datetime.now(timezone.utc) < last_dt + timedelta(hours=24):
            raise HTTPException(status_code=429, detail="Poți trimite o singură sugestie la 24 de ore. Revino mai târziu!")
    doc = {
        "user_id": uid_of(user),
        "name": user_name(user),
        "email": user.get("email", ""),
        "text": data.text.strip(),
        "status": "nou",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    res = await db.suggestions.insert_one(doc)
    doc["id"] = str(res.inserted_id)
    doc.pop("_id", None)
    return doc


@api_router.get("/admin/suggestions")
async def list_suggestions(admin: dict = Depends(require_admin)):
    sugs = await db.suggestions.find({}).sort("created_at", -1).to_list(500)
    for s in sugs:
        s["id"] = str(s.pop("_id"))
    return sugs


# ---------- admin: users management ----------
class AdminUserUpdate(BaseModel):
    email: Optional[EmailStr] = None
    name: Optional[str] = None
    plus: Optional[bool] = None
    banned: Optional[bool] = None
    role: Optional[str] = None


class PasswordReset(BaseModel):
    password: str = Field(min_length=6)


class BanIpInput(BaseModel):
    ip: str
    reason: Optional[str] = ""


@api_router.get("/admin/users")
async def admin_list_users(q: Optional[str] = None, page: int = 1, per_page: int = 20, admin: dict = Depends(require_admin)):
    query = {}
    if q:
        query = {"$or": [
            {"email": {"$regex": q, "$options": "i"}},
            {"nickname": {"$regex": q, "$options": "i"}},
            {"name": {"$regex": q, "$options": "i"}},
        ]}
    per_page = max(1, min(per_page, 100))
    page = max(1, page)
    total = await db.users.count_documents(query)
    skip = (page - 1) * per_page
    users = await db.users.find(query).sort("created_at", -1).skip(skip).limit(per_page).to_list(per_page)
    total_all = await db.users.count_documents({})
    plus = await db.users.count_documents({"$or": [{"subscription": "plus"}, {"plus": True}]})
    free = total_all - plus
    return {
        "users": [serialize_user(u) for u in users],
        "total": total,
        "page": page,
        "pages": max(1, (total + per_page - 1) // per_page),
        "per_page": per_page,
        "stats": {"total": total_all, "plus": plus, "free": free},
    }


class PendingActionInput(BaseModel):
    ids: List[str] = []
    reason: Optional[str] = None
    all: bool = False  # approve EVERY pending account at once


@api_router.get("/admin/pending-users")
async def admin_list_pending_users(page: int = 1, per_page: int = 100, admin: dict = Depends(require_admin)):
    per_page = max(1, min(per_page, 100))
    page = max(1, page)
    query = {"status": "pending"}
    total = await db.users.count_documents(query)
    skip = (page - 1) * per_page
    docs = await db.users.find(query).sort("created_at", 1).skip(skip).limit(per_page).to_list(per_page)
    items = [{
        "id": uid_of(d),
        "email": d["email"],
        "name": user_name(d),
        "avatar": user_avatar(d),
        "plus": user_is_plus(d),
        "created_at": d.get("created_at"),
    } for d in docs]
    return {
        "users": items,
        "total": total,
        "page": page,
        "pages": max(1, (total + per_page - 1) // per_page),
        "per_page": per_page,
    }


@api_router.post("/admin/pending-users/approve")
async def admin_approve_pending(data: PendingActionInput, admin: dict = Depends(require_admin)):
    now_iso = datetime.now(timezone.utc).isoformat()
    upd = {"$set": {"status": "active", "approved_at": now_iso, "approved_by": uid_of(admin)}, "$unset": {"rejection_reason": ""}}
    if data.all:
        res = await db.users.update_many({"status": "pending"}, upd)
        return {"ok": True, "updated": res.modified_count}
    oids, uids = [], []
    for uid in data.ids[:1000]:
        (oids if ObjectId.is_valid(uid) else uids).append(ObjectId(uid) if ObjectId.is_valid(uid) else uid)
    res = await db.users.update_many({"status": "pending", "$or": [{"id": {"$in": uids + [str(o) for o in oids]}}, {"_id": {"$in": oids}}]}, upd)
    return {"ok": True, "updated": res.modified_count}


@api_router.post("/admin/pending-users/reject")
async def admin_reject_pending(data: PendingActionInput, admin: dict = Depends(require_admin)):
    reason = (data.reason or "").strip()
    if not reason:
        raise HTTPException(status_code=400, detail="Motivul respingerii este obligatoriu")
    now_iso = datetime.now(timezone.utc).isoformat()
    n = 0
    for uid in data.ids:
        target = await find_user_by_id(uid)
        if target and target.get("status") == "pending":
            await db.users.update_one(
                {"_id": target["_id"]},
                {"$set": {"status": "rejected", "rejection_reason": reason,
                          "rejected_at": now_iso, "rejected_by": uid_of(admin)}},
            )
            n += 1
    return {"ok": True, "updated": n}



@api_router.put("/admin/users/{uid}")
async def admin_update_user(uid: str, data: AdminUserUpdate, admin: dict = Depends(require_admin)):
    raw = {k: v for k, v in data.model_dump().items() if v is not None}
    target = await find_user_by_id(uid)
    if not target:
        raise HTTPException(status_code=404, detail="Utilizator inexistent")
    updates = {}
    if "email" in raw:
        new_email = raw["email"].lower()
        clash = await db.users.find_one({"email": new_email, "_id": {"$ne": target["_id"]}})
        if clash:
            raise HTTPException(status_code=400, detail="Email deja folosit de alt cont")
        updates["email"] = new_email
    if "name" in raw:
        updates["nickname"] = raw["name"]
    if "plus" in raw:
        updates["subscription"] = "plus" if raw["plus"] else "free"
    if "banned" in raw:
        updates["banned"] = raw["banned"]
    if "role" in raw:
        new_role = str(raw["role"]).lower().strip()
        if new_role not in ALLOWED_ROLES:
            raise HTTPException(status_code=400, detail="Rol invalid")
        updates["role"] = new_role
    if updates:
        await db.users.update_one({"_id": target["_id"]}, {"$set": updates})
    user = await db.users.find_one({"_id": target["_id"]})
    return serialize_user(user)


@api_router.put("/admin/users/{uid}/password")
async def admin_reset_password(uid: str, data: PasswordReset, admin: dict = Depends(require_admin)):
    target = await find_user_by_id(uid)
    if not target:
        raise HTTPException(status_code=404, detail="Utilizator inexistent")
    await db.users.update_one({"_id": target["_id"]}, {"$set": {"password_hash": hash_password(data.password)}})
    return {"ok": True}


@api_router.delete("/admin/users/{uid}")
async def admin_delete_user(uid: str, admin: dict = Depends(require_admin)):
    if uid_of(admin) == uid:
        raise HTTPException(status_code=400, detail="Nu te poți șterge pe tine")
    target = await find_user_by_id(uid)
    if not target:
        raise HTTPException(status_code=404, detail="Utilizator inexistent")
    await db.users.delete_one({"_id": target["_id"]})
    return {"ok": True}


@api_router.get("/admin/banned-ips")
async def admin_banned_ips(admin: dict = Depends(require_admin)):
    ips = await db.banned_ips.find({}).sort("created_at", -1).to_list(500)
    for i in ips:
        i["id"] = str(i.pop("_id"))
    return ips


@api_router.post("/admin/ban-ip")
async def admin_ban_ip(data: BanIpInput, admin: dict = Depends(require_admin)):
    if not data.ip.strip():
        raise HTTPException(status_code=400, detail="IP invalid")
    existing = await db.banned_ips.find_one({"ip": data.ip.strip()})
    if not existing:
        await db.banned_ips.insert_one({
            "ip": data.ip.strip(),
            "reason": data.reason,
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
    return {"ok": True}


@api_router.delete("/admin/ban-ip/{ip}")
async def admin_unban_ip(ip: str, admin: dict = Depends(require_admin)):
    await db.banned_ips.delete_one({"ip": ip})
    return {"ok": True}


# ---------- admin: show edit / reorder ----------
class ShowUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    thumbnail: Optional[str] = None
    banner: Optional[str] = None
    category: Optional[str] = None
    channel: Optional[str] = None
    year: Optional[str] = None
    genres: Optional[List[str]] = None
    order: Optional[int] = None
    episodes: Optional[List[Episode]] = None
    download_disabled: Optional[bool] = None
    audio_lang: Optional[str] = None


@api_router.put("/admin/shows/{sid}")
async def admin_update_show(sid: str, data: ShowUpdate, admin: dict = Depends(require_admin)):
    updates = {}
    for k, v in data.model_dump().items():
        if v is None:
            continue
        if k == "episodes":
            updates[k] = [e for e in v]
        else:
            updates[k] = v
    if updates:
        await db.shows.update_one({"_id": ObjectId(sid)}, {"$set": updates})
        if "episodes" in updates:
            asyncio.create_task(_probe_show_durations_bg(sid))
    show = await db.shows.find_one({"_id": ObjectId(sid)})
    if not show:
        raise HTTPException(status_code=404, detail="Desen inexistent")
    return serialize_show(show)


@api_router.delete("/admin/shows/{sid}")
async def admin_delete_show(sid: str, admin: dict = Depends(require_admin)):
    await db.shows.delete_one({"_id": ObjectId(sid)})
    return {"ok": True}


@api_router.get("/admin/stats")
async def admin_stats(admin: dict = Depends(require_admin)):
    total_shows = await db.shows.count_documents({})
    episode_count_cursor = db.shows.aggregate([
        {"$project": {"n": {"$size": {"$ifNull": ["$episodes", []]}}}},
        {"$group": {"_id": None, "total": {"$sum": "$n"}}},
    ])
    agg = await episode_count_cursor.to_list(1)
    total_episodes = agg[0]["total"] if agg else 0
    return {"total_shows": total_shows, "total_episodes": total_episodes}


class ReorderInput(BaseModel):
    ordered_ids: List[str]


@api_router.post("/admin/shows/reorder")
async def admin_reorder_shows(data: ReorderInput, admin: dict = Depends(require_admin)):
    for idx, sid in enumerate(data.ordered_ids):
        await db.shows.update_one({"_id": ObjectId(sid)}, {"$set": {"order": idx}})
    return {"ok": True}


# ---------- watch progress ----------
class ProgressInput(BaseModel):
    show_id: str
    episode_number: int
    position: float = 0
    duration: float = 0
    completed: bool = False


@api_router.post("/progress")
async def save_progress(data: ProgressInput, user: dict = Depends(get_current_user)):
    key = f"{data.show_id}:{data.episode_number}"
    doc = {
        "user_id": uid_of(user),
        "key": key,
        "show_id": data.show_id,
        "episode_number": data.episode_number,
        "position": data.position,
        "duration": data.duration,
        "completed": data.completed,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.watch_progress.update_one(
        {"user_id": uid_of(user), "key": key},
        {"$set": doc},
        upsert=True,
    )
    return {"ok": True}


@api_router.get("/progress/{show_id}")
async def get_show_progress(show_id: str, user: dict = Depends(get_current_user)):
    rows = await db.watch_progress.find({"user_id": uid_of(user), "show_id": show_id}).to_list(500)
    result = {}
    for r in rows:
        result[str(r["episode_number"])] = {
            "position": r.get("position", 0),
            "duration": r.get("duration", 0),
            "completed": r.get("completed", False),
        }
    return result


# ---------- support tickets (Solicitările mele) ----------
TICKET_STATUSES = ("open", "in_progress", "resolved")
MAX_ATTACHMENT_CHARS = 4_800_000  # ~3.5MB image once base64-encoded


class TicketCreate(BaseModel):
    subject: str = Field(min_length=3, max_length=140)
    message: str = Field(min_length=5, max_length=4000)
    attachment: Optional[str] = None  # data URL "data:image/...;base64,..."


class TicketReply(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class TicketStatusUpdate(BaseModel):
    status: str


def _validate_attachment(attachment: Optional[str]) -> Optional[str]:
    if not attachment:
        return None
    if not attachment.startswith("data:image/"):
        raise HTTPException(status_code=400, detail="Atașamentul trebuie să fie o imagine")
    if len(attachment) > MAX_ATTACHMENT_CHARS:
        raise HTTPException(status_code=400, detail="Imaginea este prea mare (max ~3MB)")
    return attachment


def serialize_ticket(doc: dict) -> dict:
    return {
        "id": doc.get("id"),
        "user_id": doc.get("user_id"),
        "user_name": doc.get("user_name", ""),
        "user_email": doc.get("user_email", ""),
        "subject": doc.get("subject", ""),
        "message": doc.get("message", ""),
        "attachment": doc.get("attachment"),
        "status": doc.get("status", "open"),
        "replies": doc.get("replies", []),
        "created_at": doc.get("created_at"),
        "updated_at": doc.get("updated_at"),
    }


@api_router.post("/tickets")
async def create_ticket(data: TicketCreate, user: dict = Depends(get_current_user)):
    open_existing = await db.support_tickets.find_one({
        "user_id": uid_of(user),
        "status": {"$ne": "resolved"},
    })
    if open_existing:
        raise HTTPException(status_code=400, detail="Ai deja o solicitare deschisă. Poți deschide una nouă după ce cea curentă este rezolvată.")
    attachment = _validate_attachment(data.attachment)
    now = datetime.now(timezone.utc).isoformat()
    doc = {
        "id": str(uuid.uuid4()),
        "user_id": uid_of(user),
        "user_name": user_name(user),
        "user_email": user.get("email", ""),
        "subject": data.subject.strip(),
        "message": data.message.strip(),
        "attachment": attachment,
        "status": "open",
        "replies": [],
        "created_at": now,
        "updated_at": now,
    }
    await db.support_tickets.insert_one(doc)
    return serialize_ticket(doc)


@api_router.get("/tickets/my")
async def my_tickets(user: dict = Depends(get_current_user)):
    rows = await db.support_tickets.find({"user_id": uid_of(user)}).sort("created_at", -1).to_list(100)
    return [serialize_ticket(t) for t in rows]


@api_router.post("/tickets/{tid}/reply")
async def user_reply_ticket(tid: str, data: TicketReply, user: dict = Depends(get_current_user)):
    ticket = await db.support_tickets.find_one({"id": tid, "user_id": uid_of(user)})
    if not ticket:
        raise HTTPException(status_code=404, detail="Solicitare inexistentă")
    if ticket.get("status") == "resolved":
        raise HTTPException(status_code=400, detail="Solicitarea este rezolvată. Deschide una nouă.")
    now = datetime.now(timezone.utc).isoformat()
    reply = {"from": "user", "author": user_name(user), "text": data.text.strip(), "created_at": now}
    await db.support_tickets.update_one({"id": tid}, {"$push": {"replies": reply}, "$set": {"updated_at": now}})
    ticket = await db.support_tickets.find_one({"id": tid})
    return serialize_ticket(ticket)


@api_router.get("/admin/tickets")
async def admin_list_tickets(status: Optional[str] = None, admin: dict = Depends(require_admin)):
    query = {}
    if status and status in TICKET_STATUSES:
        query["status"] = status
    rows = await db.support_tickets.find(query).sort("updated_at", -1).to_list(500)
    return [serialize_ticket(t) for t in rows]


@api_router.post("/admin/tickets/{tid}/reply")
async def admin_reply_ticket(tid: str, data: TicketReply, admin: dict = Depends(require_admin)):
    ticket = await db.support_tickets.find_one({"id": tid})
    if not ticket:
        raise HTTPException(status_code=404, detail="Solicitare inexistentă")
    now = datetime.now(timezone.utc).isoformat()
    reply = {"from": "admin", "author": "Echipa Cartoonix", "text": data.text.strip(), "created_at": now}
    new_status = "in_progress" if ticket.get("status") == "open" else ticket.get("status")
    await db.support_tickets.update_one({"id": tid}, {"$push": {"replies": reply}, "$set": {"updated_at": now, "status": new_status}})
    # notify the ticket owner (appears in the bell)
    await db.notifications.insert_one({
        "user_id": ticket.get("user_id"),
        "title": "Răspuns la solicitarea ta",
        "body": f"Echipa Cartoonix a răspuns la „{ticket.get('subject', 'solicitarea ta')}”.",
        "cta_label": "Vezi solicitarea",
        "cta_link": "/support",
        "created_at": now,
    })
    ticket = await db.support_tickets.find_one({"id": tid})
    return serialize_ticket(ticket)


@api_router.put("/admin/tickets/{tid}/status")
async def admin_update_ticket_status(tid: str, data: TicketStatusUpdate, admin: dict = Depends(require_admin)):
    if data.status not in TICKET_STATUSES:
        raise HTTPException(status_code=400, detail="Status invalid")
    ticket = await db.support_tickets.find_one({"id": tid})
    if not ticket:
        raise HTTPException(status_code=404, detail="Solicitare inexistentă")
    now = datetime.now(timezone.utc).isoformat()
    await db.support_tickets.update_one({"id": tid}, {"$set": {"status": data.status, "updated_at": now}})
    ticket = await db.support_tickets.find_one({"id": tid})
    return serialize_ticket(ticket)


# ---------- presence & time tracking ----------
@api_router.post("/presence")
async def heartbeat(user: dict = Depends(get_current_user)):
    now = datetime.now(timezone.utc)
    # Race-safe time tracking: the elapsed delta is computed *inside* an atomic
    # aggregation-pipeline update from the document's live `last_active_ts`.
    # MongoDB serializes writes to a single document, so concurrent pings from
    # multiple tabs/devices each see the previous write and can NOT double-count
    # (previously the delta was read via get_current_user, letting N tabs add Nx time).
    await db.users.update_one(
        {"_id": user["_id"]},
        [
            {"$set": {
                "_pd": {
                    "$let": {
                        "vars": {
                            "d": {
                                "$cond": [
                                    {"$ifNull": ["$last_active_ts", False]},
                                    {"$divide": [{"$subtract": [now, "$last_active_ts"]}, 1000]},
                                    0,
                                ]
                            }
                        },
                        "in": {"$cond": [
                            {"$and": [{"$gt": ["$$d", 0]}, {"$lte": ["$$d", 90]}]},
                            {"$floor": "$$d"},
                            0,
                        ]},
                    }
                }
            }},
            {"$set": {
                "presence_seconds": {"$add": [{"$ifNull": ["$presence_seconds", 0]}, "$_pd"]},
                "last_active": now.isoformat(),
                "last_active_ts": now,
            }},
            {"$unset": "_pd"},
        ],
    )
    return {"ok": True}


@api_router.get("/presence/online")
async def online_count():
    threshold = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
    count = await db.users.count_documents({"$or": [
        {"last_active": {"$gte": threshold}},
        {"last_seen": {"$gte": threshold}},
    ]})
    return {"online": count}


# ---------- leaderboard (Clasament) ----------
def _hours_label(seconds) -> str:
    s = int(seconds or 0)
    h, m = s // 3600, (s % 3600) // 60
    if h and m:
        return f"{h}h {m}m"
    if h:
        return f"{h}h"
    return f"{m}m"


def _leaderboard_entry(u: dict, rank: int, threshold: str) -> dict:
    secs = u.get("presence_seconds", u.get("total_time_seconds", 0)) or 0
    la = u.get("last_active") or u.get("last_seen")
    return {
        "rank": rank,
        "id": uid_of(u),
        "name": user_name(u),
        "avatar": user_avatar(u),
        "plus": user_is_plus(u),
        "seconds": int(secs),
        "hours_label": _hours_label(secs),
        "online": bool(la and str(la) >= threshold),
    }


@api_router.get("/leaderboard")
async def leaderboard(q: Optional[str] = None, user: dict = Depends(get_current_user)):
    now = datetime.now(timezone.utc)
    threshold = (now - timedelta(seconds=60)).isoformat()
    NOT_ADMIN = {"role": {"$ne": "admin"}}

    top_docs = await db.users.find(NOT_ADMIN).sort("presence_seconds", -1).to_list(10)
    top = [_leaderboard_entry(u, i + 1, threshold) for i, u in enumerate(top_docs)]

    # Admins never appear in the ranking (nor as "your position").
    if str(user.get("role", "user")).lower() == "admin":
        me = None
    else:
        my_secs = user.get("presence_seconds", user.get("total_time_seconds", 0)) or 0
        my_rank = await db.users.count_documents({**NOT_ADMIN, "presence_seconds": {"$gt": my_secs}}) + 1
        me = _leaderboard_entry(user, my_rank, threshold)

    resp = {"top": top, "me": me}

    # Top 10 by points (donations/rewards wallet) — admins excluded
    pts_docs = await db.users.find({"points": {"$gt": 0}, **NOT_ADMIN}).sort("points", -1).to_list(10)
    resp["top_points"] = [{
        "rank": i + 1,
        "id": uid_of(u),
        "name": user_name(u),
        "avatar": user_avatar(u),
        "plus": user_is_plus(u),
        "points": int(u.get("points", 0) or 0),
        "online": bool((u.get("last_active") or u.get("last_seen")) and str(u.get("last_active") or u.get("last_seen")) >= threshold),
    } for i, u in enumerate(pts_docs)]

    if q and q.strip():
        docs = await db.users.find(
            {"nickname": {"$regex": re.escape(q.strip()), "$options": "i"}, **NOT_ADMIN}
        ).sort("presence_seconds", -1).to_list(20)
        results = []
        for u in docs:
            s = u.get("presence_seconds", u.get("total_time_seconds", 0)) or 0
            r = await db.users.count_documents({**NOT_ADMIN, "presence_seconds": {"$gt": s}}) + 1
            results.append(_leaderboard_entry(u, r, threshold))
        resp["results"] = results

    return resp


def _hw_pumpkin_total(doc: dict) -> int:
    return (
        int(doc.get("pumpkins", 0) or 0)
        + int(doc.get("carved", 0) or 0)
        + int(doc.get("delivered", 0) or 0)
        + len(doc.get("carvings") or [])
    )


@api_router.get("/leaderboard/halloween")
async def leaderboard_halloween(user: dict = Depends(get_current_user)):
    now = datetime.now(timezone.utc)
    threshold = (now - timedelta(seconds=60)).isoformat()
    admin_ids = [d.get("id") for d in await db.users.find({"role": "admin"}, {"id": 1}).to_list(1000)]
    pipeline = [
        {"$match": {"user_id": {"$nin": admin_ids}}},
        {"$addFields": {"total_pumpkins": {"$add": [
            {"$ifNull": ["$pumpkins", 0]},
            {"$ifNull": ["$carved", 0]},
            {"$ifNull": ["$delivered", 0]},
            {"$size": {"$ifNull": ["$carvings", []]}},
        ]}}},
        {"$match": {"total_pumpkins": {"$gt": 0}}},
        {"$sort": {"total_pumpkins": -1}},
        {"$limit": 25},
    ]
    docs = await db.halloween.aggregate(pipeline).to_list(25)
    top = []
    for d in docs:
        u = await find_user_by_id(d.get("user_id"))
        if not u:
            continue
        la = u.get("last_active") or u.get("last_seen")
        top.append({
            "rank": len(top) + 1,
            "id": uid_of(u),
            "name": user_name(u),
            "avatar": user_avatar(u),
            "plus": user_is_plus(u),
            "pumpkins": int(d.get("total_pumpkins", 0)),
            "online": bool(la and str(la) >= threshold),
        })
        if len(top) >= 10:
            break

    me = None
    if str(user.get("role", "user")).lower() != "admin":
        my_doc = await db.halloween.find_one({"user_id": uid_of(user)})
        my_total = _hw_pumpkin_total(my_doc) if my_doc else 0
        if my_total > 0:
            higher = await db.halloween.aggregate([
                {"$match": {"user_id": {"$nin": admin_ids}}},
                {"$addFields": {"total_pumpkins": {"$add": [
                    {"$ifNull": ["$pumpkins", 0]},
                    {"$ifNull": ["$carved", 0]},
                    {"$ifNull": ["$delivered", 0]},
                    {"$size": {"$ifNull": ["$carvings", []]}},
                ]}}},
                {"$match": {"total_pumpkins": {"$gt": my_total}}},
                {"$count": "n"},
            ]).to_list(1)
            my_rank = (higher[0]["n"] if higher else 0) + 1
            me = {
                "rank": my_rank, "id": uid_of(user), "name": user_name(user),
                "avatar": user_avatar(user), "plus": user_is_plus(user),
                "pumpkins": my_total, "online": True,
            }

    return {"top": top, "me": me}


# ---------- WatchParty ----------
def _wp_max_others(user: dict) -> int:
    return 4 if user_is_plus(user) else 1


async def _wp_resolve_items(refs: List[dict]) -> List[dict]:
    items = []
    for r in refs or []:
        sid = str(r.get("show_id") or "")
        try:
            num = int(r.get("episode_number"))
        except Exception:
            continue
        try:
            show = await db.shows.find_one({"_id": ObjectId(sid)})
        except Exception:
            show = None
        if not show:
            continue
        ep = next((e for e in show.get("episodes", []) if int(e.get("number", -1)) == num), None)
        if not ep:
            continue
        items.append({
            "show_id": sid,
            "show_title": show.get("title", ""),
            "thumbnail": show.get("thumbnail", ""),
            "episode_number": num,
            "episode_title": ep.get("title", ""),
            "video_url": ep.get("video_url", ""),
        })
    return items


def _wp_serialize(room: dict, viewer_id: str) -> dict:
    others_accepted = [p for p in room.get("participants", []) if p["id"] != room["owner_id"]]
    pending = [i for i in room.get("invited", []) if i.get("status") == "pending"]
    return {
        "id": room["id"],
        "owner_id": room["owner_id"],
        "owner_name": room.get("owner_name", ""),
        "owner_avatar": room.get("owner_avatar", ""),
        "status": room.get("status", "active"),
        "is_owner": viewer_id == room["owner_id"],
        "max_others": room.get("max_others", 1),
        "participants": room.get("participants", []),
        "invited": room.get("invited", []),
        "playlist": room.get("playlist", []),
        "current_index": room.get("current_index", 0),
        "is_playing": room.get("is_playing", False),
        "position": room.get("position", 0),
        "updated_at": room.get("updated_at"),
        "server_time": datetime.now(timezone.utc).isoformat(),
        "slots_used": len(others_accepted) + len(pending),
    }


async def _wp_get_room(room_id: str) -> dict:
    room = await db.watchparties.find_one({"id": room_id})
    if not room:
        raise HTTPException(status_code=404, detail="Watch party inexistent")
    return room


def _wp_is_participant(room: dict, uid: str) -> bool:
    return any(p["id"] == uid for p in room.get("participants", []))


class WPRef(BaseModel):
    show_id: str
    episode_number: int


class WPCreate(BaseModel):
    playlist: Optional[List[WPRef]] = None


class WPInvite(BaseModel):
    username: str


class WPRespond(BaseModel):
    accept: bool


class WPPlaylist(BaseModel):
    action: str  # add | remove | reorder
    show_id: Optional[str] = None
    episode_number: Optional[int] = None
    index: Optional[int] = None
    order: Optional[List[int]] = None


class WPControl(BaseModel):
    action: str  # play | pause | seek | next | prev | select
    position: Optional[float] = None
    index: Optional[int] = None


@api_router.post("/watchparty/create")
async def wp_create(data: WPCreate, user: dict = Depends(get_current_user)):
    uid = uid_of(user)
    # End any previous active room owned by this user
    await db.watchparties.update_many({"owner_id": uid, "status": "active"}, {"$set": {"status": "ended"}})
    items = await _wp_resolve_items([r.model_dump() for r in (data.playlist or [])])
    now = datetime.now(timezone.utc).isoformat()
    room = {
        "id": str(uuid.uuid4()),
        "owner_id": uid,
        "owner_name": user_name(user),
        "owner_avatar": user_avatar(user),
        "status": "active",
        "max_others": _wp_max_others(user),
        "participants": [{"id": uid, "name": user_name(user), "avatar": user_avatar(user), "joined_at": now}],
        "invited": [],
        "playlist": items,
        "current_index": 0,
        "is_playing": False,
        "position": 0,
        "updated_at": now,
        "created_at": now,
    }
    await db.watchparties.insert_one(room)
    return _wp_serialize(room, uid)


@api_router.get("/watchparty/current")
async def wp_current(user: dict = Depends(get_current_user)):
    uid = uid_of(user)
    room = await db.watchparties.find_one({"status": "active", "participants.id": uid})
    return _wp_serialize(room, uid) if room else None


@api_router.get("/watchparty/invitations")
async def wp_invitations(user: dict = Depends(get_current_user)):
    uid = uid_of(user)
    rooms = await db.watchparties.find({"status": "active", "invited": {"$elemMatch": {"id": uid, "status": "pending"}}}).to_list(20)
    return [
        {"id": r["id"], "owner_name": r.get("owner_name", ""), "owner_avatar": r.get("owner_avatar", ""),
         "playlist_count": len(r.get("playlist", []))}
        for r in rooms
    ]


@api_router.get("/watchparty/{room_id}")
async def wp_get(room_id: str, user: dict = Depends(get_current_user)):
    uid = uid_of(user)
    room = await _wp_get_room(room_id)
    invited = any(i["id"] == uid and i.get("status") == "pending" for i in room.get("invited", []))
    if not (_wp_is_participant(room, uid) or invited):
        raise HTTPException(status_code=403, detail="Nu ai acces la acest watch party")
    return _wp_serialize(room, uid)


@api_router.post("/watchparty/{room_id}/invite")
async def wp_invite(room_id: str, data: WPInvite, user: dict = Depends(get_current_user)):
    uid = uid_of(user)
    room = await _wp_get_room(room_id)
    if room["owner_id"] != uid:
        raise HTTPException(status_code=403, detail="Doar owner-ul poate invita")
    if room.get("status") != "active":
        raise HTTPException(status_code=400, detail="Watch party încheiat")
    others = [p for p in room["participants"] if p["id"] != uid]
    pending = [i for i in room["invited"] if i.get("status") == "pending"]
    if len(others) + len(pending) >= room["max_others"]:
        raise HTTPException(status_code=400, detail=f"Limită atinsă ({room['max_others']} invitați). Treci la PLUS pentru mai mulți.")
    uname = data.username.strip()
    target = await db.users.find_one({"nickname": {"$regex": f"^{re.escape(uname)}$", "$options": "i"}})
    if not target:
        raise HTTPException(status_code=404, detail=f"Utilizatorul „{uname}” nu există")
    tid = uid_of(target)
    if tid == uid:
        raise HTTPException(status_code=400, detail="Nu te poți invita pe tine")
    if _wp_is_participant(room, tid) or any(i["id"] == tid and i.get("status") == "pending" for i in room["invited"]):
        raise HTTPException(status_code=400, detail="Utilizatorul e deja invitat sau în cameră")
    now = datetime.now(timezone.utc).isoformat()
    invite = {"id": tid, "name": user_name(target), "avatar": user_avatar(target), "status": "pending", "invited_at": now}
    await db.watchparties.update_one({"id": room_id}, {"$push": {"invited": invite}})
    await db.notifications.insert_one({
        "user_id": tid,
        "type": "watchparty_invite",
        "room_id": room_id,
        "title": "Invitație Watch Party",
        "body": f"{user_name(user)} te-a invitat la un watch party.",
        "created_at": now,
    })
    room = await _wp_get_room(room_id)
    return _wp_serialize(room, uid)


@api_router.post("/watchparty/{room_id}/respond")
async def wp_respond(room_id: str, data: WPRespond, user: dict = Depends(get_current_user)):
    uid = uid_of(user)
    room = await _wp_get_room(room_id)
    now = datetime.now(timezone.utc).isoformat()

    # Always clear the invite notification for this user+room (so it can't be re-clicked)
    async def _clear_notif():
        await db.notifications.delete_many({"user_id": uid, "type": "watchparty_invite", "room_id": room_id})

    # Idempotency guard: if the user is already a participant, they've already accepted.
    if _wp_is_participant(room, uid):
        await _clear_notif()
        raise HTTPException(status_code=400, detail="Ai acceptat deja invitația.")

    # Must have a pending invite; otherwise it's no longer available.
    has_pending = any(i["id"] == uid and i.get("status") == "pending" for i in room.get("invited", []))
    if not has_pending or room.get("status") != "active":
        await _clear_notif()
        raise HTTPException(status_code=400, detail="Invitația nu mai este disponibilă sau watch party-ul s-a încheiat.")

    if not data.accept:
        await db.watchparties.update_one(
            {"id": room_id},
            {"$set": {"invited.$[e].status": "declined"}},
            array_filters=[{"e.id": uid, "e.status": "pending"}],
        )
        await _clear_notif()
        return {"ok": True, "accepted": False}

    # Capacity pre-check (best-effort)
    others = [p for p in room["participants"] if p["id"] != room["owner_id"]]
    if len(others) >= room["max_others"]:
        await _clear_notif()
        raise HTTPException(status_code=400, detail="Camera este plină")

    # Atomic accept: only matches if still active, has a pending invite, and user is NOT already a participant.
    res = await db.watchparties.update_one(
        {
            "id": room_id,
            "status": "active",
            "invited": {"$elemMatch": {"id": uid, "status": "pending"}},
            "participants.id": {"$ne": uid},
        },
        {
            "$set": {"invited.$[e].status": "accepted"},
            "$push": {"participants": {"id": uid, "name": user_name(user), "avatar": user_avatar(user), "joined_at": now}},
        },
        array_filters=[{"e.id": uid, "e.status": "pending"}],
    )
    await _clear_notif()
    if res.modified_count == 0:
        # Someone/something already handled it (concurrent accept, room ended, etc.)
        raise HTTPException(status_code=400, detail="Ai acceptat deja invitația sau watch party-ul nu mai e disponibil.")
    room = await _wp_get_room(room_id)
    return _wp_serialize(room, uid)


@api_router.post("/watchparty/{room_id}/playlist")
async def wp_playlist(room_id: str, data: WPPlaylist, user: dict = Depends(get_current_user)):
    uid = uid_of(user)
    room = await _wp_get_room(room_id)
    if room["owner_id"] != uid:
        raise HTTPException(status_code=403, detail="Doar owner-ul poate modifica lista")
    playlist = room.get("playlist", [])
    if data.action == "add":
        items = await _wp_resolve_items([{"show_id": data.show_id, "episode_number": data.episode_number}])
        if not items:
            raise HTTPException(status_code=404, detail="Episod inexistent")
        playlist = playlist + items
    elif data.action == "remove":
        if data.index is None or not (0 <= data.index < len(playlist)):
            raise HTTPException(status_code=400, detail="Index invalid")
        playlist = [p for i, p in enumerate(playlist) if i != data.index]
    elif data.action == "reorder":
        if not data.order or sorted(data.order) != list(range(len(playlist))):
            raise HTTPException(status_code=400, detail="Ordine invalidă")
        playlist = [playlist[i] for i in data.order]
    else:
        raise HTTPException(status_code=400, detail="Acțiune necunoscută")
    ci = min(room.get("current_index", 0), max(0, len(playlist) - 1))
    await db.watchparties.update_one({"id": room_id}, {"$set": {"playlist": playlist, "current_index": ci}})
    room = await _wp_get_room(room_id)
    return _wp_serialize(room, uid)


@api_router.post("/watchparty/{room_id}/control")
async def wp_control(room_id: str, data: WPControl, user: dict = Depends(get_current_user)):
    uid = uid_of(user)
    room = await _wp_get_room(room_id)
    if room["owner_id"] != uid:
        raise HTTPException(status_code=403, detail="Doar owner-ul controlează redarea")
    now = datetime.now(timezone.utc).isoformat()
    updates = {"updated_at": now}
    plen = len(room.get("playlist", []))
    ci = room.get("current_index", 0)
    if data.action == "play":
        updates["is_playing"] = True
        if data.position is not None:
            updates["position"] = max(0, data.position)
    elif data.action == "pause":
        updates["is_playing"] = False
        if data.position is not None:
            updates["position"] = max(0, data.position)
    elif data.action == "seek":
        updates["position"] = max(0, data.position or 0)
    elif data.action == "next":
        updates["current_index"] = min(ci + 1, max(0, plen - 1))
        updates["position"] = 0
        updates["is_playing"] = True
    elif data.action == "prev":
        updates["current_index"] = max(ci - 1, 0)
        updates["position"] = 0
        updates["is_playing"] = True
    elif data.action == "select":
        if data.index is None or not (0 <= data.index < plen):
            raise HTTPException(status_code=400, detail="Index invalid")
        updates["current_index"] = data.index
        updates["position"] = 0
        updates["is_playing"] = True
    else:
        raise HTTPException(status_code=400, detail="Acțiune necunoscută")
    await db.watchparties.update_one({"id": room_id}, {"$set": updates})
    room = await _wp_get_room(room_id)
    return _wp_serialize(room, uid)


@api_router.post("/watchparty/{room_id}/leave")
async def wp_leave(room_id: str, user: dict = Depends(get_current_user)):
    uid = uid_of(user)
    room = await _wp_get_room(room_id)
    if room["owner_id"] == uid:
        await db.watchparties.update_one({"id": room_id}, {"$set": {"status": "ended"}})
        return {"ok": True, "ended": True}
    await db.watchparties.update_one({"id": room_id}, {"$pull": {"participants": {"id": uid}}})
    return {"ok": True, "ended": False}


@api_router.post("/watchparty/{room_id}/end")
async def wp_end(room_id: str, user: dict = Depends(get_current_user)):
    uid = uid_of(user)
    room = await _wp_get_room(room_id)
    if room["owner_id"] != uid:
        raise HTTPException(status_code=403, detail="Doar owner-ul poate încheia")
    await db.watchparties.update_one({"id": room_id}, {"$set": {"status": "ended"}})
    return {"ok": True, "ended": True}





# ---------- promo popup (editable from admin) ----------
class PromoPopupInput(BaseModel):
    enabled: bool = False
    title: Optional[str] = ""
    message: Optional[str] = ""
    price_old: Optional[str] = ""
    price_new: Optional[str] = ""
    cta_label: Optional[str] = ""
    cta_link: Optional[str] = ""


PROMO_DEFAULT = {
    "enabled": False,
    "title": "Ofertă PLUS – acces și la aplicația TV!",
    "message": "Abonează-te acum la Cartoonix PLUS și primești GRATUIT acces și la aplicația de TV! Plată unică, o singură dată.",
    "price_old": "80 RON",
    "price_new": "50 RON",
    "cta_label": "Vreau PLUS",
    "cta_link": "/plus",
}


@api_router.get("/settings/promo-popup")
async def get_promo_popup():
    s = await db.settings.find_one({"key": "promo_popup"})
    if not s:
        return PROMO_DEFAULT
    return {k: s.get(k, PROMO_DEFAULT.get(k)) for k in PROMO_DEFAULT}


@api_router.post("/admin/promo-popup")
async def set_promo_popup(data: PromoPopupInput, admin: dict = Depends(require_admin)):
    payload = {"key": "promo_popup", **data.model_dump(), "updated_at": datetime.now(timezone.utc).isoformat()}
    await db.settings.update_one({"key": "promo_popup"}, {"$set": payload}, upsert=True)
    return {k: data.model_dump().get(k) for k in PROMO_DEFAULT}


# ---------- chat widget (floating CTA, editable from admin) ----------
class ChatWidgetInput(BaseModel):
    enabled: bool = False
    text: Optional[str] = ""
    image_url: Optional[str] = ""
    link: Optional[str] = ""


CHAT_WIDGET_DEFAULT = {
    "enabled": True,
    "text": "Hai la discuție, hai pe chat!",
    "image_url": "/chat-widget-bg.webp",
    "link": "/lobby/chat",
}


@api_router.get("/settings/chat-widget")
async def get_chat_widget():
    s = await db.settings.find_one({"key": "chat_widget"})
    if not s:
        return CHAT_WIDGET_DEFAULT
    return {k: s.get(k, CHAT_WIDGET_DEFAULT.get(k)) for k in CHAT_WIDGET_DEFAULT}


@api_router.post("/admin/chat-widget")
async def set_chat_widget(data: ChatWidgetInput, admin: dict = Depends(require_admin)):
    payload = {"key": "chat_widget", **data.model_dump(), "updated_at": datetime.now(timezone.utc).isoformat()}
    await db.settings.update_one({"key": "chat_widget"}, {"$set": payload}, upsert=True)
    return {k: data.model_dump().get(k) for k in CHAT_WIDGET_DEFAULT}


# ---------- plus widget (floating CTA, editable from admin) ----------
PLUS_WIDGET_DEFAULT = {
    "enabled": True,
    "text": "Abonează-te la Cartoonix PLUS!",
    "image_url": "/plus-widget-bg.webp",
    "link": "/plus",
}


@api_router.get("/settings/plus-widget")
async def get_plus_widget():
    s = await db.settings.find_one({"key": "plus_widget"})
    if not s:
        return PLUS_WIDGET_DEFAULT
    return {k: s.get(k, PLUS_WIDGET_DEFAULT.get(k)) for k in PLUS_WIDGET_DEFAULT}


@api_router.post("/admin/plus-widget")
async def set_plus_widget(data: ChatWidgetInput, admin: dict = Depends(require_admin)):
    payload = {"key": "plus_widget", **data.model_dump(), "updated_at": datetime.now(timezone.utc).isoformat()}
    await db.settings.update_one({"key": "plus_widget"}, {"$set": payload}, upsert=True)
    return {k: data.model_dump().get(k) for k in PLUS_WIDGET_DEFAULT}


# ---------- donate widget (floating CTA, editable from admin) ----------
DONATE_WIDGET_DEFAULT = {
    "enabled": True,
    "text": "Susține proiectul Cartoonix",
    "image_url": "/donate-widget-bg.webp",
    "link": "https://cartoonix.ro/doneaza",
}


@api_router.get("/settings/donate-widget")
async def get_donate_widget():
    s = await db.settings.find_one({"key": "donate_widget"})
    if not s:
        return DONATE_WIDGET_DEFAULT
    return {k: s.get(k, DONATE_WIDGET_DEFAULT.get(k)) for k in DONATE_WIDGET_DEFAULT}


@api_router.post("/admin/donate-widget")
async def set_donate_widget(data: ChatWidgetInput, admin: dict = Depends(require_admin)):
    payload = {"key": "donate_widget", **data.model_dump(), "updated_at": datetime.now(timezone.utc).isoformat()}
    await db.settings.update_one({"key": "donate_widget"}, {"$set": payload}, upsert=True)
    return {k: data.model_dump().get(k) for k in DONATE_WIDGET_DEFAULT}


# ---------- maintenance ----------
class MaintenanceInput(BaseModel):
    enabled: bool


@api_router.get("/settings/maintenance")
async def get_maintenance():
    s = await db.settings.find_one({"key": "maintenance"})
    return {"enabled": bool(s and s.get("enabled"))}


@api_router.post("/admin/maintenance")
async def set_maintenance(data: MaintenanceInput, admin: dict = Depends(require_admin)):
    await db.settings.update_one(
        {"key": "maintenance"},
        {"$set": {"key": "maintenance", "enabled": data.enabled, "updated_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True,
    )
    return {"enabled": data.enabled}


# ---------- /spin page availability (off by default) ----------
async def _spin_enabled() -> bool:
    s = await db.settings.find_one({"key": "spin_page"})
    return bool(s and s.get("enabled"))


@api_router.get("/settings/spin-page")
async def get_spin_page():
    return {"enabled": await _spin_enabled()}


@api_router.post("/admin/spin-page")
async def set_spin_page(data: MaintenanceInput, admin: dict = Depends(require_admin)):
    await db.settings.update_one(
        {"key": "spin_page"},
        {"$set": {"key": "spin_page", "enabled": data.enabled, "updated_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True,
    )
    return {"enabled": data.enabled}


@api_router.get("/settings/vision-page")
async def get_vision_page():
    s = await db.settings.find_one({"key": "vision_page"})
    return {"enabled": bool(s and s.get("enabled"))}


@api_router.post("/admin/vision-page")
async def set_vision_page(data: MaintenanceInput, admin: dict = Depends(require_admin)):
    await db.settings.update_one(
        {"key": "vision_page"},
        {"$set": {"key": "vision_page", "enabled": data.enabled, "updated_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True,
    )
    return {"enabled": data.enabled}


# ---------- Account approval mode (admin gates new registrations) ----------
class ToggleEnabledInput(BaseModel):
    enabled: bool


@api_router.get("/settings/account-approval")
async def get_account_approval():
    s = await db.settings.find_one({"key": "account_approval"})
    return {"enabled": bool(s and s.get("enabled"))}


@api_router.post("/admin/account-approval")
async def set_account_approval(data: ToggleEnabledInput, admin: dict = Depends(require_admin)):
    await db.settings.update_one(
        {"key": "account_approval"},
        {"$set": {"key": "account_approval", "enabled": data.enabled, "updated_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True,
    )
    return {"enabled": data.enabled}


# ---------- Global player kill-switch (disables all episode players) ----------
@api_router.get("/settings/players")
async def get_players_setting():
    s = await db.settings.find_one({"key": "players_disabled"})
    return {"disabled": bool(s and s.get("enabled"))}


@api_router.post("/admin/players-disabled")
async def set_players_disabled(data: ToggleEnabledInput, admin: dict = Depends(require_admin)):
    await db.settings.update_one(
        {"key": "players_disabled"},
        {"$set": {"key": "players_disabled", "enabled": data.enabled, "updated_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True,
    )
    return {"disabled": data.enabled}


# ---------- Halloween mode toggle (admin activates the Halloween theme on /land) ----------
class HalloweenToggleInput(BaseModel):
    enabled: bool


@api_router.get("/settings/halloween")
async def get_halloween_setting():
    s = await db.settings.find_one({"key": "halloween"})
    return {"enabled": bool(s and s.get("enabled"))}


@api_router.post("/admin/settings/halloween")
async def set_halloween_setting(data: HalloweenToggleInput, admin: dict = Depends(require_admin)):
    await db.settings.update_one(
        {"key": "halloween"},
        {"$set": {"key": "halloween", "enabled": data.enabled,
                  "updated_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True,
    )
    return {"enabled": data.enabled}


# ==================== HALLOWEEN EVENT (pumpkins) ====================
CARVE_DURATION_SECONDS = 3 * 3600
MSG_THRESHOLDS = [50, 100, 200]
ACTIVE_SECONDS_PER_PUMPKIN = 2 * 3600
HALLOWEEN_REWARD_AVATAR = "/halloween/pumpkin-carved.png"

HALLOWEEN_REWARDS = [
    {"id": "d5", "kind": "deliver", "need": 5, "reward": "points", "points": 15, "label": "Livrează 5 dovleci"},
    {"id": "d10", "kind": "deliver", "need": 10, "reward": "avatar", "label": "Livrează 10 dovleci"},
    {"id": "d20", "kind": "deliver", "need": 20, "reward": "key", "label": "Livrează 20 dovleci"},
    {"id": "s5", "kind": "sculpt", "need": 5, "reward": "points", "points": 15, "label": "Sculptează 5 dovleci"},
    {"id": "s10", "kind": "sculpt", "need": 10, "reward": "avatar", "label": "Sculptează 10 dovleci"},
    {"id": "s15", "kind": "sculpt", "need": 15, "reward": "key", "label": "Sculptează 15 dovleci"},
]


async def _require_halloween():
    s = await db.settings.find_one({"key": "halloween"})
    if not (s and s.get("enabled")):
        raise HTTPException(status_code=403, detail="Evenimentul Halloween nu este activ")


def _hw_active_seconds(user: dict) -> int:
    try:
        return int(user.get("presence_seconds", user.get("total_time_seconds", 0)) or 0)
    except (TypeError, ValueError):
        return 0


async def _hw_doc(user: dict) -> dict:
    uid = uid_of(user)
    doc = await db.halloween.find_one({"user_id": uid})
    if not doc:
        msg_count = await db.chat_messages.count_documents({"user_id": uid})
        doc = {
            "user_id": uid, "pumpkins": 0, "carved": 0, "delivered": 0, "sculpted": 0,
            "earned_awarded": 0, "base_msgs": msg_count, "base_time": _hw_active_seconds(user),
            "carvings": [], "rewards_claimed": [], "final_claimed": False, "final_voucher": None,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        await db.halloween.insert_one(doc)
    return doc


async def _hw_sync_earn(user: dict, doc: dict) -> dict:
    uid = uid_of(user)
    msg_count = await db.chat_messages.count_documents({"user_id": uid})
    eff_msgs = max(0, msg_count - int(doc.get("base_msgs", 0)))
    msg_p = sum(1 for t in MSG_THRESHOLDS if eff_msgs >= t)
    eff_time = max(0, _hw_active_seconds(user) - int(doc.get("base_time", 0)))
    time_p = eff_time // ACTIVE_SECONDS_PER_PUMPKIN
    earned_total = int(msg_p + time_p)
    awarded = int(doc.get("earned_awarded", 0))
    if earned_total > awarded:
        delta = earned_total - awarded
        await db.halloween.update_one({"user_id": uid}, {"$inc": {"pumpkins": delta}, "$set": {"earned_awarded": earned_total}})
        doc["pumpkins"] = int(doc.get("pumpkins", 0)) + delta
        doc["earned_awarded"] = earned_total
    next_msg = next((t for t in MSG_THRESHOLDS if eff_msgs < t), None)
    return {
        "messages": eff_msgs, "msg_pumpkins": msg_p, "msg_thresholds": MSG_THRESHOLDS, "next_msg": next_msg,
        "active_seconds": eff_time, "time_pumpkins": int(time_p),
        "next_time_seconds": ACTIVE_SECONDS_PER_PUMPKIN - (eff_time % ACTIVE_SECONDS_PER_PUMPKIN),
    }


def _hw_max_slots(user: dict) -> int:
    return 2 if user_is_plus(user) else 1


def _hw_carvings_state(doc: dict) -> list:
    now = datetime.now(timezone.utc)
    out = []
    for i, c in enumerate(doc.get("carvings", []) or []):
        if not c or not c.get("ready_at"):
            continue
        try:
            ready = datetime.fromisoformat(c["ready_at"])
        except Exception:
            continue
        remaining = int((ready - now).total_seconds())
        out.append({"index": i, "ready": remaining <= 0, "remaining_seconds": max(0, remaining), "ready_at": c["ready_at"]})
    return out


def _hw_status_payload(doc: dict, earn: dict, max_slots: int = 1) -> dict:
    claimed = doc.get("rewards_claimed", [])
    rewards = []
    for r in HALLOWEEN_REWARDS:
        progress = doc.get("delivered", 0) if r["kind"] == "deliver" else doc.get("sculpted", 0)
        rewards.append({**r, "progress": int(progress), "claimed": r["id"] in claimed, "eligible": progress >= r["need"] and r["id"] not in claimed})
    final_eligible = all(r["id"] in claimed for r in HALLOWEEN_REWARDS) and not doc.get("final_claimed")
    return {
        "enabled": True,
        "pumpkins": int(doc.get("pumpkins", 0)),
        "carved": int(doc.get("carved", 0)),
        "delivered": int(doc.get("delivered", 0)),
        "sculpted": int(doc.get("sculpted", 0)),
        "carvings": _hw_carvings_state(doc),
        "max_slots": max_slots,
        "carve_duration_seconds": CARVE_DURATION_SECONDS,
        "earn": earn,
        "rewards": rewards,
        "final": {"claimed": bool(doc.get("final_claimed")), "voucher": doc.get("final_voucher"), "eligible": final_eligible},
    }


@api_router.get("/halloween/status")
async def halloween_status(user: dict = Depends(get_current_user)):
    s = await db.settings.find_one({"key": "halloween"})
    if not (s and s.get("enabled")):
        return {"enabled": False}
    doc = await _hw_doc(user)
    earn = await _hw_sync_earn(user, doc)
    doc = await db.halloween.find_one({"user_id": uid_of(user)})
    return _hw_status_payload(doc, earn, _hw_max_slots(user))


class DeliverInput(BaseModel):
    count: int = 1


@api_router.post("/halloween/deliver")
async def halloween_deliver(data: DeliverInput, user: dict = Depends(get_current_user)):
    await _require_halloween()
    doc = await _hw_doc(user)
    await _hw_sync_earn(user, doc)
    doc = await db.halloween.find_one({"user_id": uid_of(user)})
    n = int(data.count)
    if n < 1:
        raise HTTPException(status_code=400, detail="Alege cel puțin un dovleac")
    if n > int(doc.get("pumpkins", 0)):
        raise HTTPException(status_code=400, detail="Nu ai suficienți dovleci")
    await db.halloween.update_one({"user_id": uid_of(user)}, {"$inc": {"pumpkins": -n, "delivered": n}})
    doc = await db.halloween.find_one({"user_id": uid_of(user)})
    return _hw_status_payload(doc, await _hw_sync_earn(user, doc), _hw_max_slots(user))


@api_router.post("/halloween/carve/start")
async def halloween_carve_start(user: dict = Depends(get_current_user)):
    await _require_halloween()
    doc = await _hw_doc(user)
    await _hw_sync_earn(user, doc)
    doc = await db.halloween.find_one({"user_id": uid_of(user)})
    max_slots = _hw_max_slots(user)
    carvings = doc.get("carvings", []) or []
    if len(carvings) >= max_slots:
        raise HTTPException(status_code=400, detail="Toate sloturile de sculptat sunt ocupate")
    if int(doc.get("pumpkins", 0)) < 1:
        raise HTTPException(status_code=400, detail="Nu ai niciun dovleac de sculptat")
    ready_at = (datetime.now(timezone.utc) + timedelta(seconds=CARVE_DURATION_SECONDS)).isoformat()
    await db.halloween.update_one({"user_id": uid_of(user)}, {"$inc": {"pumpkins": -1}, "$push": {"carvings": {"ready_at": ready_at}}})
    doc = await db.halloween.find_one({"user_id": uid_of(user)})
    return _hw_status_payload(doc, await _hw_sync_earn(user, doc), max_slots)


class CarveClaimInput(BaseModel):
    index: int = 0


@api_router.post("/halloween/carve/claim")
async def halloween_carve_claim(data: CarveClaimInput, user: dict = Depends(get_current_user)):
    await _require_halloween()
    doc = await _hw_doc(user)
    carvings = list(doc.get("carvings", []) or [])
    idx = int(data.index)
    if idx < 0 or idx >= len(carvings):
        raise HTTPException(status_code=400, detail="Slot invalid")
    c = carvings[idx]
    try:
        ready = datetime.fromisoformat(c["ready_at"])
    except Exception:
        raise HTTPException(status_code=400, detail="Slot invalid")
    if (ready - datetime.now(timezone.utc)).total_seconds() > 0:
        raise HTTPException(status_code=400, detail="Dovleacul încă nu e gata")
    carvings.pop(idx)
    await db.halloween.update_one({"user_id": uid_of(user)}, {"$inc": {"carved": 1, "sculpted": 1}, "$set": {"carvings": carvings}})
    doc = await db.halloween.find_one({"user_id": uid_of(user)})
    return _hw_status_payload(doc, await _hw_sync_earn(user, doc), _hw_max_slots(user))


async def _hw_notify_ready_carvings():
    now_iso = datetime.now(timezone.utc).isoformat()
    cursor = db.halloween.find({"carvings.0": {"$exists": True}})
    async for doc in cursor:
        carvings = doc.get("carvings") or []
        ready_idx = [i for i, c in enumerate(carvings) if c.get("ready_at", "") <= now_iso and not c.get("notified")]
        if not ready_idx:
            continue
        for i in ready_idx:
            carvings[i]["notified"] = True
        await db.halloween.update_one({"_id": doc["_id"]}, {"$set": {"carvings": carvings}})
        n = len(ready_idx)
        await db.notifications.insert_one({
            "user_id": doc.get("user_id"),
            "title": "Dovleac sculptat! 🎃",
            "body": f"{'Un dovleac este' if n == 1 else f'{n} dovleci sunt'} gata de revendicat la evenimentul Halloween.",
            "cta_label": "Revendică",
            "cta_link": "/halloween",
            "created_at": now_iso,
        })


@api_router.post("/cron/halloween-carve-notify")
async def cron_halloween_carve_notify(request: Request):
    # Cron endpoints must ack 2xx immediately; enqueue/background the actual work.
    secret = os.environ.get("WEBHOOK_CRON_SECRET", "")
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth.lower().startswith("bearer ") else ""
    if not secret or not token or not hmac.compare_digest(token, secret):
        raise HTTPException(status_code=401, detail="Unauthorized")
    asyncio.create_task(_hw_notify_ready_carvings())
    return {"ok": True}


class ClaimRewardInput(BaseModel):
    reward_id: str


async def _hw_award_points(user: dict, pts: int, note: str):
    after = await _inc_balance(user, "points", pts, source="halloween", product=note, quantity=pts)
    await db.points_ledger.insert_one({
        "user_id": uid_of(user), "type": "halloween", "points": pts, "note": note,
        "created_at": datetime.now(timezone.utc).isoformat(), "balance_before": (after or 0) - pts, "balance_after": after,
    })


@api_router.post("/halloween/reward/claim")
async def halloween_reward_claim(data: ClaimRewardInput, user: dict = Depends(get_current_user)):
    await _require_halloween()
    doc = await _hw_doc(user)
    uid = uid_of(user)
    rid = data.reward_id

    if rid == "final":
        claimed = doc.get("rewards_claimed", [])
        if not all(r["id"] in claimed for r in HALLOWEEN_REWARDS):
            raise HTTPException(status_code=400, detail="Finalizează toate cele 6 activități")
        if doc.get("final_claimed"):
            raise HTTPException(status_code=400, detail="Recompensă deja revendicată")
        await _hw_award_points(user, 20, "Halloween — bonus final")
        code = await _new_unique_voucher_code()
        await db.vouchers.insert_one({
            "code": code, "type": "plus", "points": 0, "scope": "universal",
            "target_user_id": None, "max_uses": 1, "used_count": 0, "active": True,
            "note": f"Halloween PLUS pentru {user_name(user) or user.get('email','')}",
            "source": "halloween", "created_by": uid, "created_at": datetime.now(timezone.utc).isoformat(),
        })
        await db.halloween.update_one({"user_id": uid}, {"$set": {"final_claimed": True, "final_voucher": code}})
        doc = await db.halloween.find_one({"user_id": uid})
        return _hw_status_payload(doc, await _hw_sync_earn(user, doc), _hw_max_slots(user))

    reward = next((r for r in HALLOWEEN_REWARDS if r["id"] == rid), None)
    if not reward:
        raise HTTPException(status_code=400, detail="Recompensă invalidă")
    if rid in doc.get("rewards_claimed", []):
        raise HTTPException(status_code=400, detail="Recompensă deja revendicată")
    progress = doc.get("delivered", 0) if reward["kind"] == "deliver" else doc.get("sculpted", 0)
    if progress < reward["need"]:
        raise HTTPException(status_code=400, detail="Nu îndeplinești încă cerința")

    if reward["reward"] == "points":
        await _hw_award_points(user, reward["points"], f"Halloween — {reward['label']}")
    elif reward["reward"] == "avatar":
        await db.users.update_one({"_id": user["_id"]}, {"$addToSet": {"event_avatars": HALLOWEEN_REWARD_AVATAR}})
    elif reward["reward"] == "key":
        await _inc_balance(user, "spins", 1, source="halloween", product=f"Halloween — {reward['label']}")

    await db.halloween.update_one({"user_id": uid}, {"$addToSet": {"rewards_claimed": rid}})
    doc = await db.halloween.find_one({"user_id": uid})
    return _hw_status_payload(doc, await _hw_sync_earn(user, doc), _hw_max_slots(user))


# ---------- Donate feature toggle (admin can disable the Donate page/button) ----------
class DonateToggleInput(BaseModel):
    enabled: bool


@api_router.get("/settings/donate")
async def get_donate_setting():
    s = await db.settings.find_one({"key": "donate"})
    enabled = True if not s else bool(s.get("enabled", True))
    return {"enabled": enabled}


@api_router.post("/admin/settings/donate")
async def set_donate_setting(data: DonateToggleInput, admin: dict = Depends(require_admin)):
    await db.settings.update_one(
        {"key": "donate"},
        {"$set": {"key": "donate", "enabled": data.enabled,
                  "updated_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True,
    )
    return {"enabled": data.enabled}


# ---------- Donation NIX bonus (admin-configurable % extra NIX per donation) ----------
class DonationBonusInput(BaseModel):
    percent: float


@api_router.get("/settings/donation-bonus")
async def get_donation_bonus():
    s = await db.settings.find_one({"key": "donation_bonus"})
    percent = float(s.get("percent", 0)) if s else 0.0
    return {"percent": max(0.0, percent)}


@api_router.post("/admin/settings/donation-bonus")
async def set_donation_bonus(data: DonationBonusInput, admin: dict = Depends(require_admin)):
    percent = max(0.0, float(data.percent))
    await db.settings.update_one(
        {"key": "donation_bonus"},
        {"$set": {"key": "donation_bonus", "percent": percent,
                  "updated_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True,
    )
    return {"percent": percent}


# ---------- Desktop app (download info editable from admin) ----------
DESKTOP_APP_DEFAULT = {
    "version": "0.4.0",
    "size": "99 MB",
    "url": "https://customer-assets-cm19k8pv.emergentagent.net/job_favorite-cleanup/artifacts/78734134ebe34129_Cartoonix-Desktop-Configurare-0.4.0.exe",
}


class DesktopAppInput(BaseModel):
    version: str
    size: Optional[str] = ""
    url: str
    notify: bool = False


@api_router.get("/settings/desktop-app")
async def get_desktop_app():
    s = await db.settings.find_one({"key": "desktop_app"}) or {}
    return {k: s.get(k, v) for k, v in DESKTOP_APP_DEFAULT.items()} | {"updated_at": s.get("updated_at")}


@api_router.post("/admin/settings/desktop-app")
async def set_desktop_app(data: DesktopAppInput, admin: dict = Depends(require_admin)):
    version, url = data.version.strip(), data.url.strip()
    if not version or not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Versiunea și un link valid (http/https) sunt obligatorii")
    now_iso = datetime.now(timezone.utc).isoformat()
    prev = await db.settings.find_one({"key": "desktop_app"}) or {}
    payload = {"key": "desktop_app", "version": version, "size": (data.size or "").strip(), "url": url, "updated_at": now_iso}
    await db.settings.update_one({"key": "desktop_app"}, {"$set": payload}, upsert=True)
    notified = False
    if data.notify and version != prev.get("version", DESKTOP_APP_DEFAULT["version"]):
        await db.notifications.insert_one({
            "title": f"Cartoonix Desktop {version} este disponibil!",
            "body": f"A apărut o nouă versiune a aplicației Cartoonix Desktop ({version}). Descarc-o din profilul tău, tab-ul „Aplicație Desktop”.",
            "category": "update",
            "image": "",
            "cta_label": "Descarcă acum",
            "cta_link": "/profile?tab=desktop",
            "user_id": None,
            "created_at": now_iso,
        })
        notified = True
    return {**{k: payload[k] for k in ("version", "size", "url", "updated_at")}, "notified": notified}


# ---------- Admin: donation logs (audit trail for NIX credited via donation + refund lookups) ----------
def _ledger_description(e: dict) -> str:
    t = e.get("type")
    if t == "donation":
        amt = e.get("amount")
        cur = (e.get("currency") or PLUS_CURRENCY).upper()
        bonus = float(e.get("bonus_percent") or 0)
        base = f"Donație {amt:g} {cur}" if amt is not None else "Donație"
        return base + (f" (+{bonus:g}% bonus)" if bonus > 0 else "")
    if t == "shop":
        return f"Cumpărat din magazin: {e.get('item_title') or e.get('item_id') or '—'}"
    if t == "reward":
        return f"Revendicat recompensă: {e.get('product_title') or e.get('product_id') or '—'}"
    if t == "voucher":
        return e.get("note") or "Voucher NIX folosit"
    if t == "feedback":
        return "Recompensă pentru feedback trimis"
    if t == "spin":
        return "Câștig la Spin (Mystery Box)"
    if t == "halloween":
        return e.get("note") or "Eveniment Halloween"
    return (t or "tranzacție").capitalize()


async def _donation_match_query(q: Optional[str], date_from: Optional[str], date_to: Optional[str],
                                pi: Optional[str] = None, ch: Optional[str] = None) -> dict:
    match: dict = {"product": "cartoonix_donation", "payment_status": "paid"}
    if pi:
        match["$and"] = match.get("$and", []) + [{"$or": [{"stripe_payment_intent_id": pi.strip()}, {"reconciliation.payment_intent_id": pi.strip()}]}]
    if ch:
        match["$and"] = match.get("$and", []) + [{"$or": [{"stripe_charge_id": ch.strip()}, {"reconciliation.charge_id": ch.strip()}]}]
    if q:
        q_clean = q.strip()
        or_clauses = [
            {"email": {"$regex": re.escape(q_clean), "$options": "i"}},
            {"session_id": {"$regex": re.escape(q_clean), "$options": "i"}},
        ]
        matching_users = await db.users.find({"$or": [
            {"nickname": {"$regex": re.escape(q_clean), "$options": "i"}},
            {"name": {"$regex": re.escape(q_clean), "$options": "i"}},
        ]}).to_list(200)
        uids = [uid_of(u) for u in matching_users]
        if uids:
            or_clauses.append({"user_id": {"$in": uids}})
        match["$or"] = or_clauses
    if date_from or date_to:
        rng = {}
        if date_from:
            rng["$gte"] = f"{date_from}T00:00:00+00:00"
        if date_to:
            rng["$lte"] = f"{date_to}T23:59:59.999999+00:00"
        match["updated_at"] = rng
    return match


@api_router.get("/admin/donations")
async def admin_list_donations(
    q: Optional[str] = None, date_from: Optional[str] = None, date_to: Optional[str] = None,
    pi: Optional[str] = None, ch: Optional[str] = None,
    page: int = 1, per_page: int = 20, admin: dict = Depends(require_admin),
):
    per_page = max(1, min(per_page, 100))
    page = max(1, page)
    match = await _donation_match_query(q, date_from, date_to, pi, ch)
    total = await db.payment_transactions.count_documents(match)
    skip = (page - 1) * per_page
    txns = await db.payment_transactions.find(match).sort([("updated_at", -1), ("_id", -1)]).skip(skip).limit(per_page).to_list(per_page)
    user_ids = list({t.get("user_id") for t in txns if t.get("user_id")})
    users_map = {}
    for uid in user_ids:
        u = await find_user_by_id(uid)
        if u:
            users_map[uid] = u
    donations = []
    for t in txns:
        u = users_map.get(t.get("user_id"))
        donations.append({
            "session_id": t.get("session_id"),
            "user_id": t.get("user_id"),
            "user_name": user_name(u) if u else "(cont șters)",
            "user_email": (u.get("email") if u else None) or t.get("email") or "—",
            "amount": t.get("amount"),
            "currency": (t.get("currency") or PLUS_CURRENCY).upper(),
            "points": int(t.get("points", 0)),
            "base_points": int(t.get("base_points", t.get("points", 0))),
            "bonus_percent": float(t.get("bonus_percent", 0) or 0),
            "created_at": t.get("created_at"),
            "credited_at": t.get("credited_at") or t.get("updated_at"),
            "status": t.get("payment_status"),
            **_donation_stripe_view(t),
        })
    agg = await db.payment_transactions.aggregate([
        {"$match": match},
        {"$group": {"_id": None, "total_ron": {"$sum": "$amount"}, "total_nix": {"$sum": "$points"}, "count": {"$sum": 1}}},
    ]).to_list(1)
    totals = agg[0] if agg else {"total_ron": 0, "total_nix": 0, "count": 0}
    return {
        "donations": donations,
        "total": total,
        "page": page,
        "pages": max(1, (total + per_page - 1) // per_page),
        "per_page": per_page,
        "totals": {
            "total_ron": round(float(totals.get("total_ron") or 0), 2),
            "total_nix": int(totals.get("total_nix") or 0),
            "count": int(totals.get("count") or 0),
        },
    }


@api_router.get("/admin/donations/export")
async def admin_export_donations(
    q: Optional[str] = None, date_from: Optional[str] = None, date_to: Optional[str] = None,
    pi: Optional[str] = None, ch: Optional[str] = None,
    admin: dict = Depends(require_admin),
):
    import csv
    import io
    match = await _donation_match_query(q, date_from, date_to, pi, ch)
    txns = await db.payment_transactions.find(match).sort("updated_at", -1).to_list(5000)
    user_ids = list({t.get("user_id") for t in txns if t.get("user_id")})
    users_map = {}
    for uid in user_ids:
        u = await find_user_by_id(uid)
        if u:
            users_map[uid] = u
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Data creditare NIX", "Data inițiere plată", "Data confirmare plată", "Donator", "ID utilizator", "Email",
                      "Suma", "Moneda", "NIX creditat", "NIX de bază", "Bonus %", "Sold înainte", "Sold după",
                      "Checkout Session ID", "Payment Intent ID", "Charge ID", "Customer ID", "Webhook Event ID",
                      "Verificare", "Date recuperate ulterior (sursa / data)", "Stare"])
    for t in txns:
        u = users_map.get(t.get("user_id"))
        v = _donation_stripe_view(t)
        rec = t.get("reconciliation") or {}
        writer.writerow([
            t.get("credited_at") or t.get("updated_at") or "", t.get("created_at") or "", t.get("payment_confirmed_at") or "",
            user_name(u) if u else "(cont șters)", t.get("user_id") or "",
            (u.get("email") if u else None) or t.get("email") or "",
            t.get("amount"), (t.get("currency") or "").upper(), t.get("points"), t.get("base_points", t.get("points")),
            t.get("bonus_percent", 0), t.get("balance_before", ""), t.get("balance_after", ""),
            t.get("session_id") or "", v["payment_intent_id"] or "", v["charge_id"] or "", v["customer_id"] or "",
            t.get("stripe_event_id") or "", t.get("verified_via") or "",
            f"{rec.get('source')} / {rec.get('reconciled_at')}" if rec else "", t.get("payment_status") or "",
        ])
    csv_data = "\ufeff" + buf.getvalue()
    filename = f"donatii_cartoonix_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')}.csv"
    return Response(
        content=csv_data.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@api_router.get("/admin/users/{user_id}/nix-ledger")
async def admin_user_nix_ledger(user_id: str, admin: dict = Depends(require_admin)):
    target = await find_user_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Utilizator inexistent")
    uid = uid_of(target)
    entries = await db.points_ledger.find({"user_id": uid}).sort("created_at", -1).to_list(500)
    ledger = []
    donations_total_ron = 0.0
    donations_total_nix = 0
    for e in entries:
        if e.get("type") == "donation":
            donations_total_ron += float(e.get("amount") or 0)
            donations_total_nix += int(e.get("points") or 0)
        ledger.append({
            "type": e.get("type"),
            "points": int(e.get("points", 0)),
            "description": _ledger_description(e),
            "created_at": e.get("created_at"),
            "amount": e.get("amount"),
            "currency": e.get("currency"),
            "session_id": e.get("session_id"),
        })
    return {
        "user": {
            "id": uid,
            "name": user_name(target),
            "email": target.get("email", ""),
            "points": int(target.get("points", 0)),
            "created_at": target.get("created_at"),
        },
        "donations_total_ron": round(donations_total_ron, 2),
        "donations_total_nix": donations_total_nix,
        "ledger": ledger,
    }


@api_router.get("/admin/terms-proof")
async def admin_terms_proof(user: str, admin: dict = Depends(require_admin)):
    """English PDF 'Proof of Terms and Conditions Acceptance' for one user (by ID, username or e-mail). Read-only."""
    q = user.strip()
    target = await find_user_by_id(q) or await db.users.find_one({"email": q.lower()}) or \
        await db.users.find_one({"nickname": {"$regex": f"^{re.escape(q)}$", "$options": "i"}})
    if not target:
        raise HTTPException(status_code=404, detail="Utilizator inexistent")
    await _ensure_pdf_lib()
    from terms_proof import analyse, build_terms_proof_pdf
    from starlette.concurrency import run_in_threadpool
    a = analyse(target)
    t_public = {"id": uid_of(target), "nickname": target.get("nickname") or target.get("name"), "email": target.get("email"),
                "email_verified": target.get("email_verified")}
    pdf = await run_in_threadpool(build_terms_proof_pdf, t_public, a, await _legal_entities(),
                                  datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"))
    await db.admin_audit_log.insert_one({"id": str(uuid.uuid4()), "admin_id": uid_of(admin), "admin_email": admin.get("email"),
                                         "action": "generate_terms_proof", "user_id": uid_of(target), "at": datetime.now(timezone.utc).isoformat()})
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", t_public["nickname"] or t_public["id"])
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="terms_acceptance_proof_{name}.pdf"'})


@api_router.get("/admin/users/{user_id}/nix-ledger/export")
async def admin_export_user_nix_ledger(user_id: str, admin: dict = Depends(require_admin)):
    import csv
    import io
    target = await find_user_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Utilizator inexistent")
    uid = uid_of(target)
    entries = await db.points_ledger.find({"user_id": uid}).sort("created_at", -1).to_list(500)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Data", "Tip", "Descriere", "NIX (+/-)"])
    for e in entries:
        writer.writerow([e.get("created_at") or "", e.get("type") or "", _ledger_description(e), e.get("points", 0)])
    csv_data = "\ufeff" + buf.getvalue()
    safe_name = re.sub(r"[^A-Za-z0-9_-]+", "_", user_name(target) or uid)
    filename = f"istoric_nix_{safe_name}_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')}.csv"
    return Response(
        content=csv_data.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


_LEDGER_EN = {"donation": "Donation (NIX credit)", "shop": "Shop purchase", "reward": "Reward redeemed", "voucher": "Voucher redeemed",
              "feedback": "Feedback reward", "spin": "Mystery Box reward", "halloween": "Halloween event", "advent": "Advent / Christmas reward"}


def _donation_stripe_view(t: dict) -> dict:
    rec = t.get("reconciliation") or {}
    pi = t.get("stripe_payment_intent_id") or rec.get("payment_intent_id")
    return {
        "payment_intent_id": pi,
        "charge_id": t.get("stripe_charge_id") or rec.get("charge_id"),
        "customer_id": t.get("stripe_customer_id") or rec.get("customer_id"),
        "event_id": t.get("stripe_event_id"),
        "payment_confirmed_at": t.get("payment_confirmed_at"),
        "balance_before": t.get("balance_before"),
        "balance_after": t.get("balance_after"),
        "verified_via": t.get("verified_via"),
        "reconciled": bool(rec) and not t.get("stripe_payment_intent_id"),
        "reconciliation": {k: rec.get(k) for k in ("source", "reconciled_at", "checks")} if rec else None,
        "stripe_url": stripe_dashboard_url(pi, t.get("session_id")),
        "username": t.get("username"),
    }


# ---------- Admin: NIX audit log (append-only; read-only API, no edit/delete endpoints exist) ----------
def _audit_query(user: Optional[str], pi: Optional[str], ch: Optional[str], source: Optional[str],
                 action: Optional[str], date_from: Optional[str], date_to: Optional[str]) -> dict:
    m: dict = {}
    if user:
        u = user.strip()
        m["$or"] = [{"user_id": u}, {"email": {"$regex": re.escape(u), "$options": "i"}},
                    {"username": {"$regex": re.escape(u), "$options": "i"}}]
    if pi:
        m["stripe.payment_intent_id"] = pi.strip()
    if ch:
        m["stripe.charge_id"] = ch.strip()
    if source:
        m["source"] = source
    if action:
        m["action"] = action
    if date_from or date_to:
        rng = {}
        if date_from:
            rng["$gte"] = f"{date_from}T00:00:00"
        if date_to:
            rng["$lte"] = f"{date_to}T23:59:59.999999+99"
        m["created_at"] = rng
    return m


def _audit_public(d: dict) -> dict:
    d = {k: v for k, v in d.items() if k not in ("_id",)}
    if isinstance(d.get("expires_at"), datetime):
        d["expires_at"] = d["expires_at"].isoformat()
    st = d.get("stripe") or {}
    if st.get("payment_intent_id") or st.get("checkout_session_id"):
        d["stripe_url"] = stripe_dashboard_url(st.get("payment_intent_id"), st.get("checkout_session_id"))
    return d


@api_router.get("/admin/nix-audit")
async def admin_nix_audit(user: Optional[str] = None, pi: Optional[str] = None, ch: Optional[str] = None,
                          source: Optional[str] = None, action: Optional[str] = None,
                          date_from: Optional[str] = None, date_to: Optional[str] = None,
                          page: int = 1, per_page: int = 25, admin: dict = Depends(require_admin)):
    per_page = max(1, min(per_page, 100))
    page = max(1, page)
    m = _audit_query(user, pi, ch, source, action, date_from, date_to)
    total = await db.nix_audit_log.count_documents(m)
    docs = await db.nix_audit_log.find(m).sort("seq", -1).skip((page - 1) * per_page).limit(per_page).to_list(per_page)
    return {"records": [_audit_public(d) for d in docs], "total": total, "page": page,
            "pages": max(1, (total + per_page - 1) // per_page), "retention_days": int(os.environ.get("AUDIT_RETENTION_DAYS", "730"))}


@api_router.get("/admin/nix-audit/verify")
async def admin_nix_audit_verify(admin: dict = Depends(require_admin)):
    return await verify_integrity(db)


@api_router.get("/admin/nix-audit/export")
async def admin_nix_audit_export(format: str = "csv", user: Optional[str] = None, pi: Optional[str] = None,
                                 ch: Optional[str] = None, source: Optional[str] = None, action: Optional[str] = None,
                                 date_from: Optional[str] = None, date_to: Optional[str] = None,
                                 admin: dict = Depends(require_admin)):
    import csv
    import io
    m = _audit_query(user, pi, ch, source, action, date_from, date_to)
    docs = [_audit_public(d) for d in await db.nix_audit_log.find(m).sort("seq", 1).to_list(20000)]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M")
    if format == "pdf":
        await _ensure_pdf_lib()
        from evidence_pdf import build_audit_pdf
        from starlette.concurrency import run_in_threadpool
        gen = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        pdf = await run_in_threadpool(build_audit_pdf, docs, {"user": user, "payment_intent": pi, "charge": ch, "source": source,
                                                               "action": action, "from": date_from, "to": date_to}, gen)
        return Response(content=pdf, media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="nix_audit_{stamp}.pdf"'})
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["seq", "operation_id", "created_at_utc", "user_id", "username", "email", "action", "asset", "amount",
                "balance_before", "balance_after", "source", "product", "quantity", "purchase_id", "status",
                "stripe_payment_intent_id", "stripe_charge_id", "stripe_checkout_session_id", "stripe_customer_id",
                "stripe_event_id", "ip", "ip_source", "ip_country", "cf_ray", "user_agent", "session_audit_id",
                "actor", "details_json", "record_hash"])
    for d in docs:
        st, rq = d.get("stripe") or {}, d.get("request") or {}
        w.writerow([d.get("seq"), d.get("op_id"), d.get("created_at"), d.get("user_id"), d.get("username"), d.get("email"),
                    d.get("action"), d.get("asset"), d.get("amount"), d.get("balance_before"), d.get("balance_after"),
                    d.get("source"), d.get("product"), d.get("quantity"), d.get("purchase_id"), d.get("status"),
                    st.get("payment_intent_id"), st.get("charge_id"), st.get("checkout_session_id"), st.get("customer_id"),
                    st.get("event_id"), rq.get("ip"), rq.get("ip_source"), rq.get("ip_country"), rq.get("cf_ray"),
                    rq.get("user_agent"), rq.get("session_audit_id"), d.get("actor"),
                    json.dumps(d.get("details") or {}, ensure_ascii=False, default=str), d.get("hash")])
    return Response(content=("\ufeff" + buf.getvalue()).encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="nix_audit_{stamp}.csv"'})


@api_router.get("/admin/donations/{session_id}/dispute-evidence")
async def admin_dispute_evidence(session_id: str, request: Request, admin: dict = Depends(require_admin)):
    try:
        return await _build_dispute_evidence(session_id, request, admin)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"[dispute-evidence] failed for {session_id}")
        raise HTTPException(status_code=500, detail=f"Nu am putut genera documentul: {type(e).__name__}: {str(e)[:200]}")


_PDF_LIB_READY = False
_PDF_LIB_LOCK = asyncio.Lock()


async def _ensure_pdf_lib():
    """reportlab is in requirements.txt; if a build ever skipped it, install it once at runtime."""
    global _PDF_LIB_READY
    if _PDF_LIB_READY:
        return
    try:
        import reportlab  # noqa: F401
        _PDF_LIB_READY = True
        return
    except ImportError:
        pass
    async with _PDF_LIB_LOCK:
        await _install_pdf_lib()


async def _install_pdf_lib():
    global _PDF_LIB_READY
    if _PDF_LIB_READY:
        return
    import sys
    import importlib
    try:
        import reportlab  # noqa: F401
        _PDF_LIB_READY = True
        return
    except ImportError:
        pass
    logger.warning("[pdf] reportlab missing — installing at runtime")
    proc = await asyncio.create_subprocess_exec(sys.executable, "-m", "pip", "install", "--quiet", "reportlab>=4.0.0",
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        _out, err = await asyncio.wait_for(proc.communicate(), timeout=120)
    except asyncio.TimeoutError:
        proc.kill()
        raise HTTPException(status_code=503, detail="Biblioteca PDF se instalează încă. Încearcă din nou peste un minut.")
    importlib.invalidate_caches()
    try:
        import reportlab  # noqa: F401,F811
    except ImportError:
        raise HTTPException(status_code=500, detail=f"Nu am putut instala biblioteca PDF (reportlab): {(err or b'').decode()[-200:]}")
    _PDF_LIB_READY = True


def _iso_str(v):
    """Old records may store dates as datetime objects; normalise to ISO strings."""
    if isinstance(v, datetime):
        return (v if v.tzinfo else v.replace(tzinfo=timezone.utc)).isoformat()
    return v


NA_HIST = "Not available – historical record"
LEGAL_DEFAULTS = {
    "stripe_merchant": "", "platform_operator": "", "invoice_issuer": "",
    "platform_name": "Cartoonix", "platform_url": "",
}


async def _legal_entities() -> dict:
    doc = await db.settings.find_one({"key": "legal_entities"}) or {}
    seller = f"{SELLER_INFO['name']}, CUI {SELLER_INFO['cui']}, Reg. Com. {SELLER_INFO['reg_com']}, {SELLER_INFO['address']}, {SELLER_INFO['city']}, {SELLER_INFO['county']}, Romania"
    out = {k: (doc.get(k) or "").strip() for k in LEGAL_DEFAULTS}
    out["stripe_merchant"] = out["stripe_merchant"] or seller
    out["platform_operator"] = out["platform_operator"] or seller
    out["invoice_issuer"] = out["invoice_issuer"] or seller
    out["platform_name"] = out["platform_name"] or "Cartoonix"
    return out


class LegalEntitiesInput(BaseModel):
    stripe_merchant: str = ""
    platform_operator: str = ""
    invoice_issuer: str = ""
    platform_name: str = ""
    platform_url: str = ""


@api_router.get("/admin/settings/legal-entities")
async def get_legal_entities(admin: dict = Depends(require_admin)):
    return await _legal_entities()


@api_router.post("/admin/settings/legal-entities")
async def set_legal_entities(data: LegalEntitiesInput, admin: dict = Depends(require_admin)):
    vals = {k: (getattr(data, k) or "").strip()[:600] for k in LEGAL_DEFAULTS}
    await db.settings.update_one({"key": "legal_entities"}, {"$set": {"key": "legal_entities", **vals,
                                 "updated_at": datetime.now(timezone.utc).isoformat(), "updated_by": admin.get("email")}}, upsert=True)
    return await _legal_entities()


async def _stripe_payment_details(t: dict, v: dict) -> dict:
    """Live lookup in Stripe (read-only, nothing sensitive stored). Every field may be None."""
    from starlette.concurrency import run_in_threadpool
    out = {"lookup_error": None, "disputes": []}
    if not STRIPE_API_KEY or not str(t.get("session_id") or "").startswith("cs_"):
        out["lookup_error"] = "Stripe lookup not possible for this record"
        return out
    _stripe_configure()
    try:
        sess = await run_in_threadpool(stripe.checkout.Session.retrieve, t["session_id"])
        cd = _sobj_get(sess, "customer_details") or {}
        md = _sobj_get(sess, "metadata") or {}
        out.update({"checkout_email": _sobj_get(cd, "email") or _sobj_get(sess, "customer_email"),
                    "session_created_at": _epoch_iso(_sobj_get(sess, "created")),
                    "metadata_user_id": _sobj_get(md, "user_id"),
                    "session_payment_status": _sobj_get(sess, "payment_status")})
        pi_id = v.get("payment_intent_id") or _sobj_id(_sobj_get(sess, "payment_intent"))
        if pi_id:
            pi = await run_in_threadpool(stripe.PaymentIntent.retrieve, pi_id, expand=["latest_charge"])
            ch = _sobj_get(pi, "latest_charge")
            out.update({"payment_intent_id": pi_id, "pi_status": _sobj_get(pi, "status"),
                        "pi_created_at": _epoch_iso(_sobj_get(pi, "created")),
                        "customer_id": _sobj_id(_sobj_get(pi, "customer")) or _sobj_id(_sobj_get(sess, "customer"))})
            if ch is not None and not isinstance(ch, str):
                bd = _sobj_get(ch, "billing_details") or {}
                card = _sobj_get(_sobj_get(ch, "payment_method_details"), "card") or {}
                tds = _sobj_get(card, "three_d_secure") or {}
                outcome = _sobj_get(ch, "outcome") or {}
                out.update({"charge_id": _sobj_id(ch), "charge_status": _sobj_get(ch, "status"),
                            "charge_created_at": _epoch_iso(_sobj_get(ch, "created")),
                            "billing_name": _sobj_get(bd, "name"), "billing_email": _sobj_get(bd, "email"),
                            "card_brand": _sobj_get(card, "brand"), "card_last4": _sobj_get(card, "last4"),
                            "card_country": _sobj_get(card, "country"),
                            "three_d_secure": (f"{_sobj_get(tds, 'result') or '—'} (version {_sobj_get(tds, 'version') or '—'}, "
                                               f"authentication flow: {_sobj_get(tds, 'authentication_flow') or '—'})") if tds else None,
                            "risk_level": _sobj_get(outcome, "risk_level"), "network_status": _sobj_get(outcome, "network_status"),
                            "receipt_url": _sobj_get(ch, "receipt_url"), "refunded": _sobj_get(ch, "refunded"),
                            "amount_refunded": _sobj_get(ch, "amount_refunded"), "disputed": _sobj_get(ch, "disputed")})
            try:
                dl = await run_in_threadpool(stripe.Dispute.list, payment_intent=pi_id, limit=5)
                for d in (_sobj_get(dl, "data") or []):
                    pmd = _sobj_get(_sobj_get(d, "payment_method_details"), "card") or {}
                    out["disputes"].append({"id": _sobj_id(d), "reason": _sobj_get(d, "reason"), "status": _sobj_get(d, "status"),
                                            "amount": _sobj_get(d, "amount"), "currency": _sobj_get(d, "currency"),
                                            "created_at": _epoch_iso(_sobj_get(d, "created")),
                                            "network_reason_code": _sobj_get(pmd, "network_reason_code") or _sobj_get(d, "network_reason_code"),
                                            "evidence_due_by": _epoch_iso(_sobj_get(_sobj_get(d, "evidence_details"), "due_by"))})
            except Exception as e:
                out["dispute_lookup_error"] = f"{type(e).__name__}"
    except Exception as e:
        out["lookup_error"] = f"{type(e).__name__}: {str(e)[:160]}"
    return out


def _secs_between(a, b):
    try:
        return (datetime.fromisoformat(str(b).replace("Z", "+00:00")) - datetime.fromisoformat(str(a).replace("Z", "+00:00"))).total_seconds()
    except Exception:
        return None


async def _collect_evidence(session_id: str, request: Optional[Request] = None, with_stripe: bool = True) -> dict:
    t = await db.payment_transactions.find_one({"session_id": session_id, "product": "cartoonix_donation"})
    if not t:
        raise HTTPException(status_code=404, detail="Donație inexistentă")
    u = await find_user_by_id(t.get("user_id")) if t.get("user_id") else None
    v = _donation_stripe_view(t)
    uid = t.get("user_id")
    rec = t.get("reconciliation")
    credit = await db.nix_audit_log.find_one({"source": "donation", "purchase_id": session_id}, {"_id": 0})
    ledger_credit = await db.points_ledger.find_one({"session_id": session_id, "type": "donation"})
    if credit:
        credited_at, credited_src = _iso_str(credit.get("created_at")), "append-only audit log (credit record)"
    elif ledger_credit and ledger_credit.get("created_at"):
        credited_at, credited_src = _iso_str(ledger_credit.get("created_at")), "original NIX ledger entry (legacy system)"
    elif t.get("credited_at"):
        credited_at, credited_src = _iso_str(t.get("credited_at")), "original payment record (credited_at)"
    else:
        credited_at = _iso_str(t.get("updated_at"))
        credited_src = "last update time of the original payment record (legacy; approximate)" if credited_at else None
    since = credited_at or _iso_str(t.get("created_at")) or ""
    try:
        since_dt = datetime.fromisoformat(str(since).replace("Z", "+00:00")).replace(tzinfo=None)
    except Exception:
        since_dt = datetime(1970, 1, 1)

    def _after(extra=None):
        return {"user_id": uid, "$or": [{"created_at": {"$gt": since}}, {"created_at": {"$gt": since_dt}}], **(extra or {})}

    # ---- timeline: append-only audit records + legacy ledger rows (clearly separated by origin) ----
    events = []
    for r in await db.nix_audit_log.find({"user_id": uid, "created_at": {"$gt": since}}, {"_id": 0}).sort("seq", 1).to_list(1000):
        rq = r.get("request") or {}
        events.append({"at": r.get("created_at"), "op_id": r.get("op_id"), "origin": "audit", "action": r.get("action"),
                       "asset": r.get("asset"), "amount": r.get("amount"), "before": r.get("balance_before"), "after": r.get("balance_after"),
                       "source": r.get("source"), "product": r.get("product"), "quantity": r.get("quantity"),
                       "purchase_id": r.get("purchase_id"), "ip": rq.get("ip"), "ip_source": rq.get("ip_source"), "session": rq.get("session_audit_id"),
                       "is_topup": r.get("source") == "donation"})
    audited_cutoff = (await db.nix_audit_log.find_one({}, sort=[("seq", 1)]) or {}).get("created_at")
    for e in await db.points_ledger.find(_after({"balance_after": {"$exists": False}})).to_list(2000):
        at = _iso_str(e.get("created_at"))
        if e.get("session_id") == session_id or (audited_cutoff and str(at or "") >= str(audited_cutoff)):
            continue
        pts = e.get("points")
        title = e.get("item_title") or e.get("product_title") or e.get("note")
        events.append({"at": at, "op_id": f"ledger:{e.get('_id')}", "origin": "legacy",
                       "action": "credit" if isinstance(pts, (int, float)) and pts >= 0 else "debit", "asset": "NIX", "amount": pts,
                       "before": None, "after": None, "source": e.get("type") or "operation",
                       "product": str(_LEDGER_EN.get(e.get("type")) or e.get("type") or "NIX operation") + (f": {title}" if title else ""),
                       "quantity": None, "is_topup": e.get("type") == "donation"})
    events.sort(key=lambda r: str(r.get("at") or ""))
    for ev in events:
        ev["since_credit_s"] = _secs_between(credited_at, ev["at"]) if credited_at else None
    nxt = next((i for i, ev in enumerate(events) if ev.get("is_topup")), None)
    window = events[:nxt] if nxt is not None else events
    next_topup_at = events[nxt]["at"] if nxt is not None else None

    def _is_use(ev):
        return (ev.get("asset") == "NIX" and isinstance(ev.get("amount"), (int, float)) and ev["amount"] < 0) or ev.get("action") == "key_use"
    uses = [ev for ev in window if _is_use(ev)]
    nix_spent = -sum(ev["amount"] for ev in window if ev.get("asset") == "NIX" and isinstance(ev.get("amount"), (int, float)) and ev["amount"] < 0)
    products = {}
    for ev in window:
        if ev.get("asset") == "NIX" and isinstance(ev.get("amount"), (int, float)) and ev["amount"] < 0:
            key = ev.get("product") or "NIX purchase"
            products[key] = products.get(key, 0) + 1
    keys_used = sum(1 for ev in window if ev.get("action") == "key_use")
    keys_bought = sum(int(ev.get("amount") or 0) for ev in window if ev.get("action") == "key_credit" and ev.get("source") == "shop")
    # shop: number of transactions vs. actual quantity of items (a key pack = N keys)
    key_qty_by_purchase = {ev.get("purchase_id"): int(ev.get("amount") or 0) for ev in window
                           if ev.get("action") == "key_credit" and ev.get("source") == "shop" and ev.get("purchase_id")}
    spend_events = [ev for ev in window if ev.get("asset") == "NIX" and isinstance(ev.get("amount"), (int, float)) and ev["amount"] < 0]
    shop_txns = len(spend_events)
    items_qty = sum(key_qty_by_purchase.get(ev.get("purchase_id"), int(ev.get("quantity") or 1)) for ev in spend_events)
    nix_60s = -sum(ev["amount"] for ev in spend_events if ev.get("since_credit_s") is not None and ev["since_credit_s"] <= 60)
    # rewards: NIX/keys received from Mystery Box, Advent, events (audit + legacy ledger) + non-currency prizes
    REWARD_SOURCES = ("spin", "advent", "halloween", "feedback", "xmas_shop", "voucher")
    rewards = []
    for ev in window:
        if ev.get("action") in ("credit", "key_credit") and ev.get("source") in REWARD_SOURCES and not ev.get("is_topup"):
            rewards.append({"at": ev["at"], "title": ev.get("product") or ev.get("source"), "ref": ev.get("op_id"),
                            "nix": int(ev["amount"]) if ev.get("asset") == "NIX" and isinstance(ev.get("amount"), (int, float)) else 0,
                            "origin": ev.get("origin")})
    for c in await db.reward_claims.find(_after({"cost": {"$in": [0, None]}})).to_list(300):
        at = _iso_str(c.get("created_at"))
        if not next_topup_at or str(at) < str(next_topup_at):
            rewards.append({"at": at, "title": c.get("product_title") or c.get("product_id") or "Reward", "ref": c.get("id") or str(c.get("_id")), "nix": 0, "origin": "claim"})
    rewards.sort(key=lambda b: str(b.get("at") or ""))
    first_use = uses[0]["at"] if uses else None
    auth = [{**{k: _iso_str(x.get(k)) for k in ("at",)}, **{k: x.get(k) for k in ("event", "ip", "ip_source", "ip_country", "user_agent", "session_audit_id")}}
            for x in await db.auth_audit_log.find({"user_id": uid}, {"_id": 0}).sort("at", -1).to_list(15)]
    same_amount = await db.payment_transactions.count_documents({"user_id": uid, "product": "cartoonix_donation", "payment_status": "paid",
                                                               "amount": t.get("amount"), "session_id": {"$ne": session_id}})
    prev_payments = await db.payment_transactions.count_documents({"user_id": uid, "payment_status": "paid", "session_id": {"$ne": session_id}})
    integ = None
    if credit:
        from nix_audit import record_hash
        full = await db.nix_audit_log.find_one({"op_id": credit["op_id"]})
        integ = (f"SHA-256 hash verified (append-only audit log, seq #{full.get('seq')})" if full and record_hash(full) == full.get("hash")
                 else "Hash mismatch – record may have been altered")
    stripe_live = await _stripe_payment_details(t, v) if with_stripe else {"lookup_error": "not requested", "disputes": []}
    stored_dispute = (t.get("stripe_dispute_events") or [])
    md_uid = stripe_live.get("metadata_user_id")
    card = t.get("stripe_card") or {}
    platform_url = (await _legal_entities())["platform_url"] or ((request.headers.get("origin") if request else None) or (str(request.base_url) if request else "")).rstrip("/")
    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "entities": {**(await _legal_entities()), "platform_url": platform_url},
        "txn": {
            "session_id": session_id, "amount": float(t.get("amount") or 0), "currency": (t.get("currency") or "").upper(),
            "payment_intent_id": v["payment_intent_id"] or stripe_live.get("payment_intent_id"),
            "charge_id": v["charge_id"] or stripe_live.get("charge_id"),
            "customer_id": v["customer_id"] or stripe_live.get("customer_id"), "event_id": v["event_id"],
            "payment_status": t.get("payment_status"), "stripe_status": stripe_live.get("charge_status") or stripe_live.get("pi_status"),
            "initiated_at": _iso_str(t.get("created_at")) or stripe_live.get("session_created_at"),
            "confirmed_at": t.get("payment_confirmed_at") or stripe_live.get("charge_created_at"),
            "confirmed_source": ("original record (Stripe charge time saved at verification)" if t.get("payment_confirmed_at") else
                                 "Stripe API live lookup (charge creation time)" if stripe_live.get("charge_created_at") else None),
            "card_brand": card.get("brand") or stripe_live.get("card_brand"), "card_last4": card.get("last4") or stripe_live.get("card_last4"),
            "card_country": card.get("country") or stripe_live.get("card_country"),
            "billing_name": stripe_live.get("billing_name"), "billing_email": stripe_live.get("billing_email"),
            "checkout_email": stripe_live.get("checkout_email"), "receipt_url": t.get("stripe_receipt_url") or stripe_live.get("receipt_url"),
            "three_d_secure": stripe_live.get("three_d_secure"), "risk_level": stripe_live.get("risk_level"),
            "payer_ip": None,  # Stripe does not expose the payer IP for Checkout payments via the API
            "metadata_user_id": md_uid,
            "metadata_match": (None if not md_uid else md_uid == uid),
            "verified_via": t.get("verified_via"), "livemode": t.get("stripe_livemode") if t.get("stripe_livemode") is not None else stripe_mode() == "live",
            "invoice_number": t.get("invoice_number"), "dashboard_url": v["stripe_url"],
            "stripe_lookup_error": stripe_live.get("lookup_error"),
            "refunded": stripe_live.get("refunded"), "amount_refunded": stripe_live.get("amount_refunded"),
        },
        "disputes": stripe_live.get("disputes") or [{"id": None, "reason": d.get("reason"), "status": d.get("status"), "created_at": d.get("at"),
                                                     "network_reason_code": None} for d in stored_dispute],
        "ids_origin": "original record (saved at payment time)" if t.get("stripe_payment_intent_id") else (
            f"recovered later via Stripe API reconciliation on {rec.get('reconciled_at')} (source: {rec.get('source')})" if rec else NA_HIST),
        "reconciliation": rec,
        "account": {"id": uid, "username": user_name(u) if u else t.get("username"), "email": (u or {}).get("email") or t.get("email"),
                    "email_verified": (u or {}).get("email_verified"), "created_at": _iso_str((u or {}).get("created_at")),
                    "last_login": _iso_str((u or {}).get("last_login")), "previous_payments": prev_payments,
                    "same_amount_payments": same_amount, "current_balance": int((u or {}).get("points", 0) or 0) if u else None},
        "delivery": {"nix": int(t.get("points") or 0), "base": t.get("base_points"), "bonus_percent": t.get("bonus_percent"),
                     "credited_at": credited_at, "credited_at_source": credited_src,
                     "before": (credit or {}).get("balance_before", t.get("balance_before")),
                     "after": (credit or {}).get("balance_after", t.get("balance_after")),
                     "op_id": (credit or {}).get("op_id") or (f"points_ledger:{ledger_credit.get('_id')}" if ledger_credit else f"payment_transactions:{t.get('_id')} (no separate credit record)"),
                     "op_origin": "audit" if credit else "legacy",
                     "delay_s": _secs_between(t.get("payment_confirmed_at"), credited_at) if t.get("payment_confirmed_at") and credited_at else None,
                     "integrity": integ},
        "usage": {"events_total": len(events), "window": window, "all": events, "next_topup_at": next_topup_at,
                  "first_use_at": first_use, "first_use_s": _secs_between(credited_at, first_use) if first_use and credited_at else None,
                  "nix_spent_window": nix_spent, "products": products, "keys_used": keys_used, "keys_bought": keys_bought,
                  "shop_txns": shop_txns, "items_qty": items_qty, "nix_spent_60s": nix_60s,
                  "rewards": rewards, "rewards_nix": sum(r.get("nix") or 0 for r in rewards)},
        "auth": auth,
    }


def _dispute_summary_text(d: dict) -> str:
    t, dl, us, a = d["txn"], d["delivery"], d["usage"], d["account"]
    from evidence_pdf import fmt_dt, fmt_delta
    parts = [f"On {fmt_dt(t['confirmed_at']) if t.get('confirmed_at') else 'the payment date'}, a payment of {t['amount']:.2f} {t['currency']} "
             f"(Stripe Payment Intent {t.get('payment_intent_id') or 'not available'}) was completed for the Cartoonix account "
             f"'{a.get('username') or a.get('id')}' (internal user ID {a.get('id')})."]
    if t.get("metadata_match") is True:
        parts.append("The Stripe Checkout Session metadata user_id matches this internal account ID.")
    parts.append(f"{dl['nix']} NIX (virtual currency) were credited automatically to that account"
                 + (f" at {fmt_dt(dl['credited_at'])}" if dl.get("credited_at") else "")
                 + (f", {fmt_delta(dl['delay_s'])} after Stripe confirmed the payment" if dl.get("delay_s") is not None else "") + ".")
    if dl.get("before") is not None and dl.get("after") is not None:
        parts.append(f"The account balance changed from {dl['before']} to {dl['after']} NIX.")
    if us["window"]:
        scope = f"until the next top-up on {fmt_dt(us['next_topup_at'])}" if us.get("next_topup_at") else "up to the date of this report"
        txt = f"After the credit and {scope}, the account recorded {len(us['window'])} operation(s)"
        if us["nix_spent_window"]:
            txt += f", including {us['nix_spent_window']} NIX spent"
        if us["keys_used"]:
            txt += f", {us['keys_used']} Mystery Box key(s) used"
        if us.get("shop_txns"):
            txt += f", {us['shop_txns']} purchase transaction(s) for {us['items_qty']} item(s)"
        if us.get("rewards"):
            txt += f", {len(us['rewards'])} reward(s) received" + (f" (+{us['rewards_nix']} NIX)" if us.get("rewards_nix") else "")
        txt += "."
        if us.get("nix_spent_60s"):
            txt += f" {us['nix_spent_60s']} NIX were spent within the first 60 seconds after the credit."
        if us.get("first_use_s") is not None:
            txt += f" The first usage occurred {fmt_delta(us['first_use_s'])} after the credit."
        parts.append(txt)
        parts.append("Because NIX are held in a single shared balance, this report shows the usage recorded after the credit without attributing it to a specific payment.")
    else:
        parts.append("No account activity was recorded after the credit. This report does not claim any usage of the delivered NIX.")
    parts.append("These facts are taken from the merchant's records and the Stripe API; this report does not assert who physically operated the account.")
    return " ".join(parts)


async def _build_dispute_evidence(session_id: str, request: Request, admin: dict):
    await _ensure_pdf_lib()
    from evidence_pdf import build_dispute_pdf
    from starlette.concurrency import run_in_threadpool
    data = await _collect_evidence(session_id, request)
    data["summary"] = _dispute_summary_text(data)
    pdf = await run_in_threadpool(build_dispute_pdf, data)
    await db.admin_audit_log.insert_one({"id": str(uuid.uuid4()), "admin_id": uid_of(admin), "admin_email": admin.get("email"),
                                         "action": "generate_dispute_evidence", "session_id": session_id,
                                         "at": datetime.now(timezone.utc).isoformat()})
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", data["txn"].get("payment_intent_id") or session_id)
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="dispute_evidence_{name}.pdf"'})


@api_router.get("/admin/donations/{session_id}/evidence-data")
async def admin_evidence_data(session_id: str, request: Request, kind: str = "stripe", admin: dict = Depends(require_admin)):
    """kind=stripe -> Stripe payment details JSON; kind=records -> original records CSV; kind=response -> dispute response text."""
    import csv
    import io
    if kind == "records":
        t = await db.payment_transactions.find_one({"session_id": session_id, "product": "cartoonix_donation"}, {"_id": 0})
        if not t:
            raise HTTPException(status_code=404, detail="Donație inexistentă")
        d = await _collect_evidence(session_id, request, with_stripe=False)
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["record_type", "origin", "operation_id", "timestamp_utc", "action", "asset", "amount", "balance_before", "balance_after", "source", "product", "ip", "session_audit_id"])
        w.writerow(["payment", "original", f"payment_transactions:{session_id}", t.get("created_at"), "payment", t.get("currency"), t.get("amount"), "", "", "stripe_checkout", json.dumps({k: v for k, v in t.items() if k not in ("stripe_card",)}, default=str, ensure_ascii=False), "", ""])
        for ev in d["usage"]["all"]:
            w.writerow(["nix_operation", ev["origin"], ev["op_id"], ev["at"], ev["action"], ev["asset"], ev["amount"], ev.get("before"), ev.get("after"), ev["source"], ev["product"], ev.get("ip") or "", ev.get("session") or ""])
        return Response(content=("\ufeff" + buf.getvalue()).encode("utf-8"), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="original_records_{session_id[:24]}.csv"'})
    d = await _collect_evidence(session_id, request, with_stripe=True)
    if kind == "response":
        t, dl, us = d["txn"], d["delivery"], d["usage"]
        disp = next((x for x in d["disputes"] if x.get("id")), None)
        lines = ["Dear Stripe Disputes Team,", "",
                 f"We are responding to the dispute{(' ' + disp['id']) if disp else ''} regarding Payment Intent {t.get('payment_intent_id') or session_id}"
                 + (f" (reason: {disp.get('reason')})" if disp and disp.get('reason') else "") + ".", "",
                 _dispute_summary_text(d), "",
                 "Supporting evidence (attached PDF \"Dispute Evidence – Digital Goods Delivery Report\"):",
                 f"- Stripe identifiers: Payment Intent {t.get('payment_intent_id') or 'n/a'}, Charge {t.get('charge_id') or 'n/a'}, Checkout Session {session_id}.",
                 f"- Automatic delivery record {dl['op_id']} ({'append-only audit log' if dl['op_origin'] == 'audit' else 'legacy record'}).",
                 f"- Account activity after the credit: {len(us['window'])} operation(s) recorded.",
                 f"- Card used: {(t.get('card_brand') or 'n/a').upper()} ending {t.get('card_last4') or 'n/a'}" + (f"; 3D Secure: {t['three_d_secure']}" if t.get("three_d_secure") else "") + ".",
                 "", "The product is a digital good (virtual currency) delivered instantly to the customer's online account; no shipping applies.",
                 "", "Kind regards,", d["entities"]["platform_operator"]]
        return {"text": "\n".join(lines)}
    return {"stripe": d["txn"], "disputes": d["disputes"], "ids_origin": d["ids_origin"], "reconciliation": d["reconciliation"]}


class ReconcileInput(BaseModel):
    dry_run: bool = True
    session_id: Optional[str] = None   # sync ONE transaction
    user_id: Optional[str] = None      # sync all transactions of ONE user
    limit: int = 40                    # global batches stay small so the request never times out


async def _reconcile_one(t: dict, dry_run: bool, admin: dict) -> dict:
    """Recover Stripe ids for ONE paid transaction. Writes only when every check passes, into a separate
    `reconciliation` sub-document, after snapshotting the original document."""
    from starlette.concurrency import run_in_threadpool
    sid = t.get("session_id") or ""
    if not sid.startswith("cs_"):
        return {"session_id": sid, "result": "ambiguous", "reason": "no Checkout Session id"}
    try:
        try:
            sess = await run_in_threadpool(stripe.checkout.Session.retrieve, sid, expand=["payment_intent"])
        except stripe.InvalidRequestError:
            raise
        except Exception:
            sess = await run_in_threadpool(stripe.checkout.Session.retrieve, sid)
    except Exception as e:
        msg = getattr(e, "user_message", None) or str(e)
        return {"session_id": sid, "result": "error", "error": f"{type(e).__name__}: {msg}"[:300]}
    checks, problems = [], []
    if _sobj_get(sess, "id") == sid:
        checks.append("session id match")
    md = _sobj_get(sess, "metadata") or {}
    md_uid = _sobj_get(md, "user_id")
    if md_uid:
        (checks if md_uid == t.get("user_id") else problems).append("metadata.user_id")
    else:
        em = (_sobj_get(_sobj_get(sess, "customer_details"), "email") or _sobj_get(sess, "customer_email") or "").lower()
        (checks if em and em == (t.get("email") or "").lower() else problems).append("customer e-mail")
    if t.get("product") == "cartoonix_donation":
        (checks if _sobj_get(sess, "amount_total") == int(round(float(t.get("amount") or 0) * 100)) else problems).append("amount")
    (checks if (_sobj_get(sess, "currency") or "").lower() == (t.get("currency") or "").lower() else problems).append("currency")
    (checks if _sobj_get(sess, "payment_status") in ("paid", "no_payment_required") else problems).append("payment status paid")
    pi = _sobj_get(sess, "payment_intent")
    pi_id, charge_id, cust = _sobj_id(pi), None, _sobj_id(_sobj_get(sess, "customer"))
    confirmed_at = None
    if pi_id:
        try:
            pi_obj = pi if not isinstance(pi, str) else await run_in_threadpool(stripe.PaymentIntent.retrieve, pi_id)
            charge_id = _sobj_id(_sobj_get(pi_obj, "latest_charge"))
            cust = cust or _sobj_id(_sobj_get(pi_obj, "customer"))
            confirmed_at = _epoch_iso(_sobj_get(pi_obj, "created"))
            (checks if _sobj_get(pi_obj, "amount_received") == _sobj_get(sess, "amount_total") else problems).append("payment intent amount")
            if not charge_id:  # older API versions: charges list
                ch_list = _sobj_get(_sobj_get(pi_obj, "charges"), "data") or []
                charge_id = _sobj_id(ch_list[0]) if ch_list else None
        except Exception as e:
            problems.append(f"payment intent lookup ({type(e).__name__}: {str(e)[:80]})")
    else:
        problems.append("no payment intent on session")
    if problems:
        return {"session_id": sid, "result": "ambiguous", "reason": "failed checks: " + ", ".join(problems),
                "payment_intent_id": pi_id}
    rec = {"payment_intent_id": pi_id, "charge_id": charge_id, "customer_id": cust, "payment_created_at": confirmed_at,
           "source": "Stripe API: checkout.sessions.retrieve + payment_intents.retrieve (by stored Checkout Session id)",
           "checks": checks, "reconciled_at": datetime.now(timezone.utc).isoformat(), "reconciled_by": admin.get("email")}
    if not dry_run:
        snap = dict(t)
        snap["_orig_id"] = snap.pop("_id")
        await db.db_backup_snapshots.insert_one({"collection": "payment_transactions", "reason": "before stripe reconciliation",
                                                 "taken_at": rec["reconciled_at"], "by": admin.get("email"), "document": snap})
        await db.payment_transactions.update_one({"_id": t["_id"], "reconciliation": {"$exists": False}},
                                                 {"$set": {"reconciliation": rec}})
        await db.stripe_reconciliation_log.insert_one({"id": str(uuid.uuid4()), "session_id": sid, **rec})
    return {"session_id": sid, "result": "matched", "payment_intent_id": pi_id, "charge_id": charge_id, "customer_id": cust}


@api_router.post("/admin/stripe/reconcile")
async def admin_stripe_reconcile(data: ReconcileInput, admin: dict = Depends(require_admin)):
    """Recover pi_/ch_/cus_ for paid transactions missing them: one transaction, one user, or a small batch."""
    if not STRIPE_API_KEY:
        raise HTTPException(status_code=500, detail="Stripe nu este configurat pe server (lipsește cheia).")
    q = {"payment_status": "paid", "product": {"$in": list(INVOICE_PRODUCTS.keys())},
         "stripe_payment_intent_id": {"$in": [None, ""]}, "reconciliation": {"$exists": False}}
    if data.session_id:
        q = {"session_id": data.session_id.strip(), "payment_status": "paid"}
    elif data.user_id:
        q["user_id"] = data.user_id.strip()
    total = await db.payment_transactions.count_documents(q)
    limit = max(1, min(int(data.limit or 40), 100))
    cands = await db.payment_transactions.find(q).sort("created_at", -1).limit(limit).to_list(limit)
    _stripe_configure()
    results = []
    for t in cands:
        v = _donation_stripe_view(t)
        if data.session_id and v["payment_intent_id"] and v["charge_id"]:
            results.append({"session_id": t.get("session_id"), "result": "already", "payment_intent_id": v["payment_intent_id"],
                            "charge_id": v["charge_id"]})
            continue
        if data.session_id and t.get("reconciliation"):
            # previous partial reconciliation (e.g. charge missing): allow a fresh attempt
            await db.payment_transactions.update_one({"_id": t["_id"]}, {"$rename": {"reconciliation": "reconciliation_previous"}})
            t.pop("reconciliation", None)
        results.append(await _reconcile_one(t, data.dry_run, admin))
    matched = [r for r in results if r["result"] in ("matched", "already")]
    return {"dry_run": data.dry_run, "candidates": total, "processed": len(cands), "remaining": max(0, total - len(cands)) if data.dry_run else max(0, total - len([r for r in results if r["result"] in ("matched", "already")])),
            "stripe_mode": stripe_mode(), "matched": matched,
            "ambiguous": [r for r in results if r["result"] == "ambiguous"],
            "errors": [r for r in results if r["result"] == "error"], "backup": "per-document snapshots in db_backup_snapshots" if not data.dry_run else None}


# ---------- Advent calendar (days 7..24 December, Romania time) ----------
ADVENT_FIRST_DAY, ADVENT_LAST_DAY = 7, 24


def _advent_today():
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo("Europe/Bucharest")).date()
    season = today.year if today.month >= 7 else today.year - 1
    return today, season


def _advent_unlocked(day: int, today, season: int) -> bool:
    return today >= datetime(season, 12, day).date()


@api_router.get("/advent")
async def advent_state(user: dict = Depends(get_current_user)):
    today, season = _advent_today()
    docs = await db.advent_opens.find({"user_id": uid_of(user), "season": season}, {"_id": 0, "day": 1}).to_list(50)
    is_dec = today.year == season and today.month == 12
    return {
        "season": season,
        "today": today.day if is_dec else None,
        "unlocked": [d for d in range(ADVENT_FIRST_DAY, ADVENT_LAST_DAY + 1) if _advent_unlocked(d, today, season)],
        "opened": sorted(d["day"] for d in docs),
        "prizes": {str(d["day"]): _advent_prize_labels(d["day"]) for d in docs},
    }


@api_router.post("/advent/{day}/open")
async def advent_open(day: int, user: dict = Depends(get_current_user)):
    if day < ADVENT_FIRST_DAY or day > ADVENT_LAST_DAY:
        raise HTTPException(status_code=400, detail="Zi invalidă")
    today, season = _advent_today()
    if not _advent_unlocked(day, today, season):
        raise HTTPException(status_code=403, detail=f"Ușița pentru {day} decembrie se deschide în ziua respectivă.")
    uid = uid_of(user)
    now_iso = datetime.now(timezone.utc).isoformat()
    from pymongo.errors import DuplicateKeyError
    try:
        res = await db.advent_opens.update_one(
            {"user_id": uid, "season": season, "day": day},
            {"$setOnInsert": {"id": str(uuid.uuid4()), "opened_at": now_iso}},
            upsert=True,
        )
        inserted = res.upserted_id is not None
    except DuplicateKeyError:
        inserted = False
    if not inserted:  # already opened -> never grant twice
        return {"ok": True, "day": day, "already": True, "prizes": _advent_prize_labels(day)}
    granted = []
    for p in ADVENT_PRIZES.get(day, []):
        try:
            granted.append(await _advent_grant(user, p, day, now_iso))
        except Exception as e:  # never lose the rest of the prizes because of one
            logger.error(f"Advent grant failed day={day} prize={p}: {e}")
    fresh = await find_user_by_id(uid) or user
    return {"ok": True, "day": day, "prizes": _advent_prize_labels(day), "granted": granted,
            "user": serialize_user(fresh)}


# Prizes per day. Avatars (12/17/23) and the frame (22) are TEMPORARY placeholders
# until the owner uploads the final Christmas assets — swap the paths here.
ADVENT_AVATAR_12 = "/xmas/avatar-snowman.svg"
ADVENT_AVATAR_17 = "/xmas/avatar-squirtle.svg"
ADVENT_AVATAR_23 = "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/607eee3eb931246d_Magical%20Santa%20Avatar%20with%20Golden%20Sparkles.png"
ADVENT_FRAME_22 = "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/356e18061d77dc96_animated.png"
ADVENT_PRIZES = {
    7: [{"type": "nix", "n": 10}],
    8: [{"type": "keys", "n": 1}],
    9: [{"type": "keys", "n": 1}],
    10: [{"type": "letters", "n": 5}],
    11: [{"type": "nix", "n": 10}],
    12: [{"type": "avatar", "path": ADVENT_AVATAR_12, "title": "Avatar special de Crăciun"}],
    13: [{"type": "letters", "n": 2}, {"type": "keys", "n": 1}],
    14: [{"type": "letters", "n": 5}],
    15: [{"type": "item", "item": "scooby_car_part", "title": "Piesă mașină Scooby Doo"}],
    16: [{"type": "nix", "n": 15}],
    17: [{"type": "avatar", "path": ADVENT_AVATAR_17, "title": "Avatar special de Crăciun"}],
    18: [{"type": "keys", "n": 1}],
    19: [{"type": "nix", "n": 10}, {"type": "keys", "n": 1}],
    20: [{"type": "letters", "n": 5}],
    21: [{"type": "keys", "n": 1}],
    22: [{"type": "frame", "path": ADVENT_FRAME_22, "title": "Ramă specială animată de Crăciun"}],
    23: [{"type": "avatar", "path": ADVENT_AVATAR_23, "title": "Avatar special de Crăciun"}],
    24: [{"type": "plus_invite"}],
}


def _advent_prize_label(p: dict) -> str:
    t, n = p["type"], int(p.get("n", 1))
    if t == "nix":
        return f"{n} NIX"
    if t == "keys":
        return "1 cheie spin" if n == 1 else f"{n} chei spin"
    if t == "letters":
        return "1 scrisoare de Crăciun" if n == 1 else f"{n} scrisori de Crăciun"
    if t == "plus_invite":
        return "Invitație Cartoonix PLUS"
    return p.get("title", "Premiu")


def _advent_prize_labels(day: int) -> list:
    return [_advent_prize_label(p) for p in ADVENT_PRIZES.get(day, [])]


async def _advent_claim(user: dict, now_iso: str, **fields):
    doc = {"id": str(uuid.uuid4()), "user_id": uid_of(user), "user_name": user_name(user),
           "user_email": user.get("email", ""), "cost": 0, "status": "fulfilled",
           "created_at": now_iso, "fulfilled_at": now_iso, "source": "advent", **fields}
    await db.reward_claims.insert_one(doc)


async def _advent_grant(user: dict, p: dict, day: int, now_iso: str, source_label: str = "") -> dict:
    t, n, uid = p["type"], int(p.get("n", 1)), uid_of(user)
    if t == "nix":
        label = source_label or f"Calendar Advent – {day} decembrie"
        after = await _inc_balance(user, "points", n, source="xmas_shop" if source_label else "advent", product=label, quantity=n)
        await db.points_ledger.insert_one({"user_id": uid, "type": "advent", "points": n,
                                           "item_title": label, "created_at": now_iso,
                                           "balance_before": (after or 0) - n, "balance_after": after})
    elif t == "keys":
        await _inc_balance(user, "spins", n, source="xmas_shop" if source_label else "advent",
                           product=source_label or f"Calendar Advent – {day} decembrie", quantity=n)
    elif t == "letters":
        await db.users.update_one({"_id": user["_id"]}, {"$inc": {"xmas_letters": n}})
    elif t == "avatar":
        await db.users.update_one({"_id": user["_id"]}, {"$addToSet": {"event_avatars": p["path"]}})
        await _advent_claim(user, now_iso, product_id=f"advent_{day}_avatar", product_title=f"{p['title']} (Advent {day} dec.)",
                            kind="avatar_unlock", avatar_path=p["path"], unlocked=True)
    elif t == "frame":
        await db.users.update_one({"_id": user["_id"]}, {"$addToSet": {"frames_unlocked": p["path"]}})
        await _advent_claim(user, now_iso, product_id=f"advent_{day}_frame", product_title=f"{p['title']} (Advent {day} dec.)",
                            kind="frame_unlock", frame_path=p["path"])
    elif t == "item":
        await _advent_claim(user, now_iso, product_id=f"advent_{day}_{p['item']}", product_title=p["title"],
                            kind="item", item=p["item"])
    elif t == "plus_invite":
        code = await _new_unique_voucher_code()
        await db.vouchers.insert_one({
            "code": code, "type": "plus", "points": 0, "scope": "universal",
            "target_user_id": None, "max_uses": 1, "used_count": 0, "active": True,
            "note": f"Invitație PLUS din {source_label or 'Calendarul Advent'} ({user_name(user) or user.get('email', '')})",
            "source": "xmas_shop" if source_label else "advent", "created_by": uid, "created_at": now_iso,
        })
        await _advent_claim(user, now_iso, product_id="xmas_shop_plus_invite" if source_label else "advent_plus_invite",
                            product_title="Invitație Cartoonix PLUS (Schimbul de scrisori)" if source_label else "Invitație Cartoonix PLUS (Advent)",
                            kind="plus_invite", voucher_code=code)
    return {"type": t, "label": _advent_prize_label(p)}



# ---------- UI settings (avatar frames, etc.) ----------
class UISettingsInput(BaseModel):
    avatar_frames_enabled: bool


@api_router.get("/settings/ui")
async def get_ui_settings():
    s = await db.settings.find_one({"key": "ui"})
    # default: frames enabled (true) unless admin turned them off
    enabled = True if not s else bool(s.get("avatar_frames_enabled", True))
    return {"avatar_frames_enabled": enabled}


@api_router.post("/admin/settings/ui")
async def set_ui_settings(data: UISettingsInput, admin: dict = Depends(require_admin)):
    await db.settings.update_one(
        {"key": "ui"},
        {"$set": {
            "key": "ui",
            "avatar_frames_enabled": data.avatar_frames_enabled,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }},
        upsert=True,
    )
    return {"avatar_frames_enabled": data.avatar_frames_enabled}


# ==================== CHAT MODERATION (admin) ====================
class MuteInput(BaseModel):
    user_id: str
    duration: str = "1h"  # one of MUTE_DURATIONS keys


class ModUserInput(BaseModel):
    user_id: str


@api_router.post("/admin/chat/mute")
async def admin_mute_user(data: MuteInput, admin: dict = Depends(require_admin)):
    if data.duration not in MUTE_DURATIONS:
        raise HTTPException(status_code=400, detail="Durată invalidă")
    target = await find_user_by_id(data.user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Utilizator inexistent")
    if target.get("role") == "admin":
        raise HTTPException(status_code=400, detail="Nu poți da mute unui administrator")
    minutes = MUTE_DURATIONS[data.duration]
    if minutes is None:
        until = datetime(9999, 12, 31, tzinfo=timezone.utc)
    else:
        until = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    await db.users.update_one({"_id": target["_id"]}, {"$set": {"muted_until": until.isoformat()}})
    return {"ok": True, "muted_until": until.isoformat()}


@api_router.post("/admin/chat/unmute")
async def admin_unmute_user(data: ModUserInput, admin: dict = Depends(require_admin)):
    target = await find_user_by_id(data.user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Utilizator inexistent")
    await db.users.update_one({"_id": target["_id"]}, {"$set": {"muted_until": None}})
    return {"ok": True}


@api_router.post("/admin/chat/ban")
async def admin_chat_ban(data: ModUserInput, admin: dict = Depends(require_admin)):
    target = await find_user_by_id(data.user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Utilizator inexistent")
    if target.get("role") == "admin":
        raise HTTPException(status_code=400, detail="Nu poți bana un administrator")
    await db.users.update_one({"_id": target["_id"]}, {"$set": {"banned": True}})
    return {"ok": True}


@api_router.post("/admin/chat/unban")
async def admin_chat_unban(data: ModUserInput, admin: dict = Depends(require_admin)):
    target = await find_user_by_id(data.user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Utilizator inexistent")
    await db.users.update_one({"_id": target["_id"]}, {"$set": {"banned": False}})
    return {"ok": True}


@api_router.delete("/admin/chat/message/{msg_id}")
async def admin_delete_message(msg_id: str, admin: dict = Depends(require_admin)):
    try:
        oid = ObjectId(msg_id)
    except Exception:
        raise HTTPException(status_code=400, detail="ID invalid")
    res = await db.chat_messages.update_one(
        {"_id": oid},
        {"$set": {"deleted": True, "deleted_by": user_name(admin), "deleted_at": datetime.now(timezone.utc).isoformat()}},
    )
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Mesaj inexistent")
    return {"ok": True}


@api_router.delete("/admin/chat/clear")
async def admin_clear_chat(room: str = "global", admin: dict = Depends(require_admin)):
    if room not in ("global", "plus"):
        room = "global"
    res = await db.chat_messages.delete_many({"room": room})
    return {"ok": True, "deleted": res.deleted_count, "room": room}


@api_router.get("/admin/chat/messages")
async def admin_recent_messages(room: str = "global", admin: dict = Depends(require_admin)):
    if room not in ("global", "plus"):
        room = "global"
    msgs = await db.chat_messages.find({"room": room}).sort("created_at", -1).limit(80).to_list(80)
    out = []
    for m in msgs:
        d = dict(m)
        d["id"] = str(d.pop("_id"))
        out.append(d)
    return out


@api_router.get("/admin/chat/moderation")
async def admin_moderation_lists(admin: dict = Depends(require_admin)):
    now_iso = datetime.now(timezone.utc).isoformat()
    muted = await db.users.find({"muted_until": {"$gt": now_iso}}).to_list(500)
    banned = await db.users.find({"banned": True}).to_list(500)
    return {
        "muted": [serialize_user(u) for u in muted],
        "banned": [serialize_user(u) for u in banned],
    }


# ==================== CHAT MODERATION (moderator + admin) ====================
# Moderatorii pot: suspenda temporar un utilizator (5/10/15 min) și șterge un mesaj.
@api_router.post("/mod/chat/mute")
async def mod_mute_user(data: MuteInput, mod: dict = Depends(require_moderator)):
    if data.duration not in MOD_MUTE_DURATIONS:
        raise HTTPException(status_code=400, detail="Durată invalidă (doar 5, 10 sau 15 minute)")
    target = await find_user_by_id(data.user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Utilizator inexistent")
    if target.get("role") in STAFF_ROLES:
        raise HTTPException(status_code=400, detail="Nu poți suspenda un membru al echipei")
    minutes = MUTE_DURATIONS[data.duration]
    until = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    await db.users.update_one({"_id": target["_id"]}, {"$set": {"muted_until": until.isoformat()}})
    return {"ok": True, "muted_until": until.isoformat()}


@api_router.delete("/mod/chat/message/{msg_id}")
async def mod_delete_message(msg_id: str, mod: dict = Depends(require_moderator)):
    try:
        oid = ObjectId(msg_id)
    except Exception:
        raise HTTPException(status_code=400, detail="ID invalid")
    res = await db.chat_messages.update_one(
        {"_id": oid},
        {"$set": {"deleted": True, "deleted_by": user_name(mod), "deleted_at": datetime.now(timezone.utc).isoformat()}},
    )
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Mesaj inexistent")
    return {"ok": True}


# ==================== CartoonixTV BOT config ====================
class BotConfigInput(BaseModel):
    enabled: bool = False
    interval_minutes: int = 30
    messages: List[str] = []
    room: str = "global"  # global | plus | both


DEFAULT_BOT_CFG = {"enabled": False, "interval_minutes": 30, "messages": [], "room": "global"}


@api_router.get("/admin/chat/bot")
async def get_bot_config(admin: dict = Depends(require_admin)):
    s = await db.settings.find_one({"key": "chat_bot"})
    if not s:
        return DEFAULT_BOT_CFG
    return {
        "enabled": bool(s.get("enabled", False)),
        "interval_minutes": int(s.get("interval_minutes", 30)),
        "messages": s.get("messages", []),
        "room": s.get("room", "global"),
    }


@api_router.post("/admin/chat/bot")
async def set_bot_config(data: BotConfigInput, admin: dict = Depends(require_admin)):
    room = data.room if data.room in ("global", "plus", "both") else "global"
    interval = max(1, int(data.interval_minutes or 30))
    messages = [m.strip() for m in (data.messages or []) if m and m.strip()][:50]
    await db.settings.update_one(
        {"key": "chat_bot"},
        {"$set": {
            "key": "chat_bot",
            "enabled": bool(data.enabled),
            "interval_minutes": interval,
            "messages": messages,
            "room": room,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }},
        upsert=True,
    )
    return {"enabled": bool(data.enabled), "interval_minutes": interval, "messages": messages, "room": room}


# ==================== Announcement bar (homepage) ====================
class AnnouncementInput(BaseModel):
    enabled: bool = False
    text: str = ""
    link_url: Optional[str] = ""
    bg_color: str = "#ec1c24"
    text_color: str = "#ffffff"


@api_router.get("/settings/announcement")
async def get_announcement():
    s = await db.settings.find_one({"key": "announcement"})
    if not s:
        return {"enabled": False, "text": "", "link_url": "", "bg_color": "#ec1c24", "text_color": "#ffffff"}
    return {
        "enabled": bool(s.get("enabled", False)),
        "text": s.get("text", ""),
        "link_url": s.get("link_url", ""),
        "bg_color": s.get("bg_color", "#ec1c24"),
        "text_color": s.get("text_color", "#ffffff"),
    }


@api_router.post("/admin/settings/announcement")
async def set_announcement(data: AnnouncementInput, admin: dict = Depends(require_admin)):
    await db.settings.update_one(
        {"key": "announcement"},
        {"$set": {
            "key": "announcement",
            "enabled": bool(data.enabled),
            "text": data.text.strip(),
            "link_url": (data.link_url or "").strip(),
            "bg_color": data.bg_color or "#ec1c24",
            "text_color": data.text_color or "#ffffff",
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }},
        upsert=True,
    )
    return {"ok": True}


# ==================== Popup announcement ====================
class PopupInput(BaseModel):
    enabled: bool = False
    title: str = ""
    body: str = ""
    image_url: Optional[str] = ""
    link_url: Optional[str] = ""
    link_label: Optional[str] = ""


@api_router.get("/settings/popup")
async def get_popup():
    s = await db.settings.find_one({"key": "popup"})
    if not s:
        return {"enabled": False, "id": "", "title": "", "body": "", "image_url": "", "link_url": "", "link_label": ""}
    return {
        "enabled": bool(s.get("enabled", False)),
        "id": s.get("updated_at", ""),
        "title": s.get("title", ""),
        "body": s.get("body", ""),
        "image_url": s.get("image_url", ""),
        "link_url": s.get("link_url", ""),
        "link_label": s.get("link_label", ""),
    }


@api_router.post("/admin/settings/popup")
async def set_popup(data: PopupInput, admin: dict = Depends(require_admin)):
    await db.settings.update_one(
        {"key": "popup"},
        {"$set": {
            "key": "popup",
            "enabled": bool(data.enabled),
            "title": data.title.strip(),
            "body": data.body.strip(),
            "image_url": (data.image_url or "").strip(),
            "link_url": (data.link_url or "").strip(),
            "link_label": (data.link_label or "").strip(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }},
        upsert=True,
    )
    return {"ok": True}



@api_router.get("/")
async def root():
    return {"message": "Cartoonix API"}


# ---------- admin: global avatar reset ----------
@api_router.post("/admin/reset-avatars")
async def admin_reset_avatars(admin: dict = Depends(require_admin)):
    """Reset ALL users' avatar to the default avatar."""
    res = await db.users.update_many({}, {"$set": {"avatar_url": DEFAULT_AVATAR}})
    return {"ok": True, "updated": res.modified_count, "default_avatar": DEFAULT_AVATAR}


# ---------- Jellyfin (Cartoonix TV) account provisioning — PLUS only ----------
def _jellyfin_client() -> httpx.AsyncClient:
    url, key = _jellyfin_conf()
    if not url or not key:
        logger.error(f"[jellyfin] not configured (url_set={bool(url)}, key_set={bool(key)})")
        missing = f"URL: {'OK' if url else 'LIPSĂ'}, Cheie: {'OK' if key else 'LIPSĂ'}"
        raise HTTPException(status_code=503, detail=f"Cartoonix TV nu este configurat momentan ({missing}). Verifică backend/.env și repornește backend-ul.")
    return httpx.AsyncClient(
        base_url=url,
        headers={
            "Authorization": f'MediaBrowser Token="{key}"',
            "Accept": "application/json",
        },
        timeout=httpx.Timeout(20.0, connect=6.0),
    )


async def _jellyfin_find_user(http: httpx.AsyncClient, name: str):
    r = await http.get("/Users")
    if r.status_code != 200:
        raise HTTPException(status_code=502, detail="Nu s-a putut contacta serverul Cartoonix TV")
    wanted = name.strip().casefold()
    for u in r.json():
        if str(u.get("Name", "")).strip().casefold() == wanted:
            return u
    return None


class JellyfinRegisterInput(BaseModel):
    password: str = Field(min_length=6, max_length=200)


@api_router.get("/jellyfin/status")
async def jellyfin_status(user: dict = Depends(get_current_user)):
    # Cartoonix TV accounts were discontinued.
    raise HTTPException(status_code=410, detail="Contul Cartoonix TV nu mai este disponibil")
    if not user_is_plus(user):
        raise HTTPException(status_code=403, detail="Cartoonix TV este disponibil doar pentru membrii Cartoonix PLUS")
    email = user.get("email", "")
    async with _jellyfin_client() as http:
        existing = await _jellyfin_find_user(http, email)
    jellyfin_url, _ = _jellyfin_conf()
    return {"exists": existing is not None, "username": email, "jellyfin_url": jellyfin_url}


@api_router.post("/jellyfin/register")
async def jellyfin_register(data: JellyfinRegisterInput, user: dict = Depends(get_current_user)):
    # Cartoonix TV accounts were discontinued.
    raise HTTPException(status_code=410, detail="Contul Cartoonix TV nu mai este disponibil")
    if not user_is_plus(user):
        raise HTTPException(status_code=403, detail="Cartoonix TV este disponibil doar pentru membrii Cartoonix PLUS")
    email = user.get("email", "")
    if not email:
        raise HTTPException(status_code=400, detail="Contul tău nu are o adresă de email validă")
    async with _jellyfin_client() as http:
        existing = await _jellyfin_find_user(http, email)
        if existing:
            raise HTTPException(status_code=409, detail="Ai deja un cont Cartoonix TV cu acest email. Folosește parola setată pentru a te conecta.")
        r = await http.post("/Users/New", json={"Name": email, "Password": data.password})
        if r.status_code == 401:
            raise HTTPException(status_code=502, detail="Cheia serverului Cartoonix TV este invalidă")
        if r.status_code == 403:
            raise HTTPException(status_code=502, detail="Cheia serverului Cartoonix TV nu are drepturi suficiente")
        if r.status_code not in (200, 204):
            raise HTTPException(status_code=502, detail=f"Nu s-a putut crea contul Cartoonix TV ({r.status_code})")
        created = {}
        try:
            created = r.json()
        except Exception:
            pass
    await db.users.update_one(
        {"_id": user["_id"]},
        {"$set": {"jellyfin_username": email, "jellyfin_created_at": datetime.now(timezone.utc).isoformat()}},
    )
    jellyfin_url, _ = _jellyfin_conf()
    return {"ok": True, "username": email, "jellyfin_user_id": created.get("Id"), "jellyfin_url": jellyfin_url}


# ============================================================================
# Cartoonix Cinema — săli de difuzare cu locuri, sincronizare, lumini, chat
# ============================================================================
CINEMA_HALLS = [1, 2]
CINEMA_IDLE_SECONDS = 600  # 10 min fără prezență -> locul se eliberează
_cinema_idx_done = False


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _now_dt():
    return datetime.now(timezone.utc)


def _seat_label(row: int, col: int) -> str:
    return f"Rândul {chr(65 + row)}, Locul {col + 1}"


def _cinema_default(hall: int) -> dict:
    return {
        "hall": hall,
        "name": f"Sala {hall}",
        "subtitle": "Cinema Principal" if hall == 1 else "Sala Clasică",
        "poster": "",
        "starts_label": "",
        "duration_min": 0,
        "status": "open" if hall == 1 else "closed",  # closed | open | live | ended
        "lights": "on",  # on | off
        "movie_url": "",
        "movie_title": "",
        "ads": [],  # [{url, title}]
        "rows": 8, "cols": 12, "plus_rows": 4,
        "started_at": None,
        "updated_at": _now_iso(),
    }


async def _ensure_cinema_idx():
    global _cinema_idx_done
    if _cinema_idx_done:
        return
    try:
        await db.cinema_seats.create_index([("hall", 1), ("seat_id", 1)], unique=True)
        await db.cinema_seats.create_index([("hall", 1), ("user_id", 1)])
    except Exception:
        pass
    _cinema_idx_done = True


async def _get_hall(hall: int) -> dict:
    await _ensure_cinema_idx()
    doc = await db.cinema_sessions.find_one({"hall": hall})
    if not doc:
        doc = _cinema_default(hall)
        try:
            await db.cinema_sessions.insert_one(dict(doc))
        except Exception:
            pass
        return doc
    # backfill any newly-added default fields on legacy docs
    defaults = _cinema_default(hall)
    missing = {k: v for k, v in defaults.items() if k not in doc and k != "_id"}
    if missing:
        await db.cinema_sessions.update_one({"hall": hall}, {"$set": missing})
        doc.update(missing)
    return doc


def _pub_hall(h: dict) -> dict:
    return {k: h.get(k) for k in ("hall", "name", "subtitle", "poster", "starts_label", "duration_min", "status", "lights", "movie_url", "movie_title", "rows", "cols", "plus_rows", "started_at")}


CINEMA_SPECIAL_DEFAULT = {"enabled": False, "title": "", "subtitle": "", "description": "",
                          "date_label": "", "time_label": "", "location": "", "poster": "", "hall": 1}


async def _get_cinema_schedule():
    s = await db.settings.find_one({"key": "cinema_schedule"})
    return (s or {}).get("items", [])


async def _get_cinema_special():
    s = await db.settings.find_one({"key": "cinema_special"})
    if not s:
        return dict(CINEMA_SPECIAL_DEFAULT)
    return {k: s.get(k, CINEMA_SPECIAL_DEFAULT.get(k)) for k in CINEMA_SPECIAL_DEFAULT}


async def _cinema_cleanup(hall: int):
    thr = (_now_dt() - timedelta(seconds=CINEMA_IDLE_SECONDS)).isoformat()
    try:
        await db.cinema_seats.delete_many({"hall": hall, "last_seen": {"$lt": thr}})
    except Exception:
        pass


async def _cinema_donors(limit: int = 20) -> list:
    docs = await db.users.find({"points": {"$gt": 0}, "role": {"$ne": "admin"}}).sort("points", -1).to_list(limit)
    return [{"name": user_name(u), "avatar": user_avatar(u), "plus": user_is_plus(u), "points": int(u.get("points", 0) or 0)} for u in docs]


@api_router.get("/cinema")
async def cinema_list(user: dict = Depends(get_current_user)):
    out = []
    for hall in CINEMA_HALLS:
        h = await _get_hall(hall)
        await _cinema_cleanup(hall)
        cnt = await db.cinema_seats.count_documents({"hall": hall})
        item = {**_pub_hall(h), "occupied": cnt, "capacity": h.get("rows", 8) * h.get("cols", 12)}
        if h.get("status") == "live" and h.get("started_at"):
            try:
                item["position_sec"] = max(0.0, (_now_dt() - datetime.fromisoformat(h["started_at"])).total_seconds())
            except Exception:
                item["position_sec"] = 0.0
        out.append(item)
    return {
        "halls": out,
        "is_plus": user_is_plus(user),
        "schedule": await _get_cinema_schedule(),
        "special": await _get_cinema_special(),
    }


@api_router.get("/cinema/tickets")
async def cinema_tickets(user: dict = Depends(get_current_user)):
    docs = await db.cinema_tickets.find({"user_id": uid_of(user)}).sort("created_at", -1).to_list(50)
    for d in docs:
        d.pop("_id", None)
    return docs


@api_router.get("/cinema/{hall}")
async def cinema_state(hall: int, user: dict = Depends(get_current_user)):
    if hall not in CINEMA_HALLS:
        raise HTTPException(status_code=404, detail="Sală inexistentă")
    h = await _get_hall(hall)
    await _cinema_cleanup(hall)
    seats = await db.cinema_seats.find({"hall": hall}).to_list(2000)
    my = next((s for s in seats if s.get("user_id") == uid_of(user)), None)
    seat_map = [{"seat_id": s["seat_id"], "row": s["row"], "col": s["col"],
                 "nickname": s.get("nickname"), "plus": s.get("plus", False),
                 "mine": s.get("user_id") == uid_of(user)} for s in seats]
    resp = {
        **_pub_hall(h),
        "seats": seat_map,
        "my_seat": my["seat_id"] if my else None,
        "occupied": len(seats),
        "capacity": h.get("rows", 8) * h.get("cols", 12),
        "is_plus": user_is_plus(user),
    }
    if h.get("status") == "open":
        resp["ads"] = h.get("ads", [])
        resp["donors"] = await _cinema_donors()
    if h.get("status") == "live" and h.get("started_at"):
        try:
            resp["position_sec"] = max(0.0, (_now_dt() - datetime.fromisoformat(h["started_at"])).total_seconds())
        except Exception:
            resp["position_sec"] = 0.0
    return resp


class SeatPick(BaseModel):
    seat_id: str


def _parse_seat(seat_id: str):
    m = re.match(r"^R(\d+)C(\d+)$", seat_id or "")
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


@api_router.post("/cinema/{hall}/seat")
async def cinema_pick_seat(hall: int, body: SeatPick, user: dict = Depends(get_current_user)):
    from pymongo.errors import DuplicateKeyError
    if hall not in CINEMA_HALLS:
        raise HTTPException(status_code=404, detail="Sală inexistentă")
    h = await _get_hall(hall)
    if h.get("status") != "open":
        raise HTTPException(status_code=400, detail="Sala nu este deschisă pentru alegerea locurilor")
    parsed = _parse_seat(body.seat_id)
    if not parsed:
        raise HTTPException(status_code=400, detail="Loc invalid")
    row, col = parsed
    if row < 0 or col < 0 or row >= h.get("rows", 8) or col >= h.get("cols", 12):
        raise HTTPException(status_code=400, detail="Loc în afara sălii")
    is_plus = user_is_plus(user)
    if row < h.get("plus_rows", 4) and not is_plus:
        raise HTTPException(status_code=403, detail="Acest loc este rezervat exclusiv membrilor Cartoonix PLUS")
    await _cinema_cleanup(hall)
    me = uid_of(user)
    now = _now_iso()
    old = await db.cinema_seats.find_one({"hall": hall, "user_id": me})
    if old and old.get("seat_id") == body.seat_id:
        await db.cinema_seats.update_one({"_id": old["_id"]}, {"$set": {"last_seen": now}})
    else:
        try:
            await db.cinema_seats.insert_one({
                "hall": hall, "seat_id": body.seat_id, "row": row, "col": col,
                "user_id": me, "nickname": user_name(user) or "Anonim",
                "plus": is_plus, "reserved_at": now, "last_seen": now,
            })
        except DuplicateKeyError:
            raise HTTPException(status_code=409, detail="Acest loc tocmai a fost ocupat")
        if old:
            await db.cinema_seats.delete_one({"_id": old["_id"]})
    # generate/refresh the souvenir ticket for today (design only)
    today = _now_dt().strftime("%Y-%m-%d")
    code = f"CX-{hall}-{secrets.token_hex(3).upper()}"
    await db.cinema_tickets.update_one(
        {"user_id": me, "hall": hall, "date": today},
        {"$set": {"hall_name": h.get("name"), "seat_label": _seat_label(row, col),
                  "movie_title": h.get("movie_title") or "Program special Cartoonix", "updated_at": now},
         "$setOnInsert": {"code": code, "created_at": now}},
        upsert=True,
    )
    ticket = await db.cinema_tickets.find_one({"user_id": me, "hall": hall, "date": today})
    if ticket:
        ticket.pop("_id", None)
    return {"ok": True, "seat_id": body.seat_id, "ticket": ticket}


@api_router.post("/cinema/{hall}/heartbeat")
async def cinema_heartbeat(hall: int, user: dict = Depends(get_current_user)):
    res = await db.cinema_seats.update_one(
        {"hall": hall, "user_id": uid_of(user)},
        {"$set": {"last_seen": _now_iso()}},
    )
    return {"ok": res.matched_count > 0}


@api_router.post("/cinema/{hall}/leave")
async def cinema_leave(hall: int, user: dict = Depends(get_current_user)):
    await db.cinema_seats.delete_many({"hall": hall, "user_id": uid_of(user)})
    return {"ok": True}


# ---- cinema chat (izolat de chat-ul global) ----
class CinemaChatInput(BaseModel):
    text: str = Field(min_length=1, max_length=200)


@api_router.get("/cinema/{hall}/chat")
async def cinema_get_chat(hall: int, after: Optional[str] = None, user: dict = Depends(get_current_user)):
    q = {"hall": hall}
    if after:
        q["created_at"] = {"$gt": after}
    docs = await db.cinema_chat.find(q).sort("created_at", 1).to_list(200)
    for d in docs:
        d["id"] = str(d.pop("_id"))
    return docs


@api_router.post("/cinema/{hall}/chat")
async def cinema_post_chat(hall: int, body: CinemaChatInput, user: dict = Depends(get_current_user)):
    if hall not in CINEMA_HALLS:
        raise HTTPException(status_code=404, detail="Sală inexistentă")
    if user.get("role") != "admin" and user_is_muted(user):
        raise HTTPException(status_code=403, detail="Ai fost redus la tăcere și nu poți trimite mesaje.")
    doc = {
        "hall": hall, "user_id": uid_of(user), "name": user_name(user) or "Anonim",
        "avatar": user_avatar(user), "plus": user_is_plus(user), "donor": user_is_donor(user),
        "role": user.get("role", "user"), "text": body.text.strip(), "created_at": _now_iso(),
    }
    oid = ObjectId()
    doc["_id"] = oid
    await db.cinema_chat.insert_one(doc)
    doc["id"] = str(doc.pop("_id"))
    return doc


# ---- admin ----
class CinemaAdminUpdate(BaseModel):
    name: Optional[str] = None
    subtitle: Optional[str] = None
    poster: Optional[str] = None
    starts_label: Optional[str] = None
    duration_min: Optional[int] = None
    status: Optional[str] = None       # closed | open | live | ended
    lights: Optional[str] = None       # on | off
    movie_url: Optional[str] = None
    movie_title: Optional[str] = None
    ads: Optional[list] = None
    rows: Optional[int] = None
    cols: Optional[int] = None
    plus_rows: Optional[int] = None


@api_router.get("/admin/cinema")
async def admin_cinema_get(admin: dict = Depends(require_admin)):
    out = []
    for hall in CINEMA_HALLS:
        h = await _get_hall(hall)
        cnt = await db.cinema_seats.count_documents({"hall": hall})
        d = dict(h)
        d.pop("_id", None)
        d["occupied"] = cnt
        out.append(d)
    return out


@api_router.get("/admin/cinema/page")
async def admin_cinema_page(admin: dict = Depends(require_admin)):
    return {"schedule": await _get_cinema_schedule(), "special": await _get_cinema_special()}


class CinemaScheduleIn(BaseModel):
    items: list = []


@api_router.post("/admin/cinema/schedule")
async def admin_cinema_schedule(body: CinemaScheduleIn, admin: dict = Depends(require_admin)):
    items = []
    for it in (body.items or []):
        if not isinstance(it, dict):
            continue
        items.append({
            "time": str(it.get("time", "")).strip(),
            "title": str(it.get("title", "")).strip(),
            "subtitle": str(it.get("subtitle", "")).strip(),
            "hall_label": str(it.get("hall_label", "")).strip(),
            "poster": str(it.get("poster", "")).strip(),
        })
    await db.settings.update_one({"key": "cinema_schedule"}, {"$set": {"key": "cinema_schedule", "items": items}}, upsert=True)
    return {"ok": True, "items": items}


class CinemaSpecialIn(BaseModel):
    enabled: bool = False
    title: Optional[str] = ""
    subtitle: Optional[str] = ""
    description: Optional[str] = ""
    date_label: Optional[str] = ""
    time_label: Optional[str] = ""
    location: Optional[str] = ""
    poster: Optional[str] = ""
    hall: Optional[int] = 1


@api_router.post("/admin/cinema/special")
async def admin_cinema_special(body: CinemaSpecialIn, admin: dict = Depends(require_admin)):
    doc = {"key": "cinema_special", **body.model_dump()}
    await db.settings.update_one({"key": "cinema_special"}, {"$set": doc}, upsert=True)
    return {"ok": True, "special": body.model_dump()}


@api_router.post("/admin/cinema/{hall}")
async def admin_cinema_update(hall: int, body: CinemaAdminUpdate, admin: dict = Depends(require_admin)):
    if hall not in CINEMA_HALLS:
        raise HTTPException(status_code=404, detail="Sală inexistentă")
    h = await _get_hall(hall)
    upd = {"updated_at": _now_iso()}
    for f in ("name", "subtitle", "poster", "starts_label", "movie_url", "movie_title"):
        v = getattr(body, f)
        if v is not None:
            upd[f] = v
    if body.duration_min is not None and int(body.duration_min) >= 0:
        upd["duration_min"] = int(body.duration_min)
    if body.lights in ("on", "off"):
        upd["lights"] = body.lights
    if body.ads is not None:
        upd["ads"] = [{"url": str(a.get("url", "")).strip(), "title": str(a.get("title", "")).strip()}
                      for a in body.ads if isinstance(a, dict) and str(a.get("url", "")).strip()]
    for f in ("rows", "cols", "plus_rows"):
        v = getattr(body, f)
        if v is not None and int(v) >= 0:
            upd[f] = int(v)
    if body.status in ("closed", "open", "live", "ended"):
        upd["status"] = body.status
        if body.status == "live" and not h.get("started_at"):
            upd["started_at"] = _now_iso()
        if body.status == "open":
            upd["started_at"] = None
    await db.cinema_sessions.update_one({"hall": hall}, {"$set": upd})
    h2 = await _get_hall(hall)
    d = dict(h2)
    d.pop("_id", None)
    return d


@api_router.post("/admin/cinema/{hall}/clear-seats")
async def admin_cinema_clear(hall: int, admin: dict = Depends(require_admin)):
    res = await db.cinema_seats.delete_many({"hall": hall})
    return {"ok": True, "removed": res.deleted_count}



app.include_router(api_router)
app.include_router(create_oidc_router(db, find_user_by_id, uid_of, user_name, resolve_oidc_app_user))
app.add_middleware(AuditContextMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------- seed ----------
DEMO_SHOWS = [
    {
        "title": "Captain Nova",
        "description": "Un supererou mascat apără orașul neon de forțele întunericului în aventuri pline de acțiune.",
        "thumbnail": "https://static.prod-images.emergentagent.com/jobs/d62dd950-d3ee-4e8f-8661-5ce4364784fd/images/031236dfef77d08885c3e0c4fb5b828f4e26baf3b9bc1d3155d2093383dedd7c.png",
        "banner": "https://static.prod-images.emergentagent.com/jobs/d62dd950-d3ee-4e8f-8661-5ce4364784fd/images/76a50c88ba7bd95171c0c4c5440190a2abc123034b77e4425ef587d9926b54eb.png",
        "category": "Populare acum",
        "channel": "Cartoon Network",
        "year": "2003",
        "genres": ["Acțiune", "Supereroi"],
    },
    {
        "title": "Space Buddies",
        "description": "Un copil astronaut și prietenul lui extraterestru explorează planete colorate și pline de surprize.",
        "thumbnail": "https://static.prod-images.emergentagent.com/jobs/d62dd950-d3ee-4e8f-8661-5ce4364784fd/images/832401c62380cc3f454c3db411987ec3685b7e67741cfd4deb5e2856acc4da82.png",
        "category": "Populare acum",
        "channel": "Jetix",
        "year": "2005",
        "genres": ["Aventură", "SF"],
    },
    {
        "title": "Ninja Force",
        "description": "Trei războinici ninja apără satul de umbre folosind arte marțiale și puteri secrete.",
        "thumbnail": "https://static.prod-images.emergentagent.com/jobs/d62dd950-d3ee-4e8f-8661-5ce4364784fd/images/c27c5f671b01b6977313ed30d737c72110b691f93df2bdc01c7809a7d247ed7f.png",
        "category": "Jetix Clasice",
        "channel": "Jetix",
        "year": "2004",
        "genres": ["Acțiune", "Arte marțiale"],
    },
    {
        "title": "Buddy & Rex",
        "description": "Doi prieteni animale trăiesc cele mai amuzante aventuri într-o comedie plină de energie.",
        "thumbnail": "https://static.prod-images.emergentagent.com/jobs/d62dd950-d3ee-4e8f-8661-5ce4364784fd/images/81e8a562457d6c4acd31b235085e81fcb3b18238bc7c2f338e168de5ec9cf2f6.png",
        "category": "Comedii",
        "channel": "Boomerang",
        "year": "2001",
        "genres": ["Comedie"],
    },
    {
        "title": "Luna Magica",
        "description": "O tânără vrăjitoare și micul ei dragon descoperă lumea magiei într-o aventură fermecată.",
        "thumbnail": "https://static.prod-images.emergentagent.com/jobs/d62dd950-d3ee-4e8f-8661-5ce4364784fd/images/6d006af20ec32c576faf383647d597debe0d1e656fdb19e5bca194cd553c4d6c.png",
        "category": "Fantezie",
        "channel": "Minimax",
        "year": "2006",
        "genres": ["Fantezie", "Magie"],
    },
    {
        "title": "Turbo Racers",
        "description": "Curse futuriste cu mașini spectaculoase pe piste de neon la viteze amețitoare.",
        "thumbnail": "https://static.prod-images.emergentagent.com/jobs/d62dd950-d3ee-4e8f-8661-5ce4364784fd/images/8ae0559159b9f0017458565ea11bf050a52a132987cf6d5de2b416d4720bc525.png",
        "category": "Acțiune",
        "channel": "Cartoon Network",
        "year": "2007",
        "genres": ["Acțiune", "Curse"],
    },
    {
        "title": "Monster Pals",
        "description": "Un copil curajos și un monstru prietenos pornesc în aventuri prin pădurea fermecată.",
        "thumbnail": "https://static.prod-images.emergentagent.com/jobs/d62dd950-d3ee-4e8f-8661-5ce4364784fd/images/760ba3ab1aab116042a0a0a7ece291fda41c94502972a8a9b839734552c10921.png",
        "category": "Fantezie",
        "channel": "Minimax",
        "year": "2008",
        "genres": ["Aventură", "Fantezie"],
    },
    {
        "title": "Mega Bot",
        "description": "Un robot uriaș pilotat de un copil apără orașul de amenințări gigantice.",
        "thumbnail": "https://static.prod-images.emergentagent.com/jobs/d62dd950-d3ee-4e8f-8661-5ce4364784fd/images/6cc909d1567574c80131c9b09b54b8ba587188e2918a57e0069e89d41fade342.png",
        "category": "Acțiune",
        "channel": "Cartoon Network",
        "year": "2005",
        "genres": ["Acțiune", "Roboți"],
    },
]

SAMPLE_VIDEOS = [
    "https://commondatastorage.googleapis.com/gtv-videos-bucket/sample/BigBuckBunny.mp4",
    "https://commondatastorage.googleapis.com/gtv-videos-bucket/sample/ElephantsDream.mp4",
    "https://commondatastorage.googleapis.com/gtv-videos-bucket/sample/ForBiggerBlazes.mp4",
    "https://commondatastorage.googleapis.com/gtv-videos-bucket/sample/ForBiggerEscapes.mp4",
]


@app.on_event("startup")
async def startup():
    try:
        await ensure_audit_indexes(db)
    except Exception as e:
        logger.error(f"Audit index creation failed: {e}")
    try:
        await _renumber_invoices_once()
    except Exception as e:
        logger.error(f"Invoice renumbering failed: {e}")
    # Index creation is best-effort: on a large/imported production DB a unique index can fail
    # (e.g. duplicate emails) — that must NOT crash startup and take the whole API down (520).
    try:
        await db.users.create_index("email", unique=True)
    except Exception as e:
        logger.warning(f"Could not create unique email index (falling back to non-unique): {e}")
        try:
            await db.users.create_index("email")
        except Exception as e2:
            logger.warning(f"Could not create email index at all: {e2}")
    try:
        await db.advent_opens.create_index([("user_id", 1), ("season", 1), ("day", 1)], unique=True)
    except Exception as e:
        logger.warning(f"Could not create advent_opens index: {e}")

    for idx in (("otp_verifications", "email", {"unique": True}),
                ("otp_verifications", "expiresAt", {"expireAfterSeconds": 0})):
        coll, field, opts = idx
        try:
            await db[coll].create_index(field, **opts)
        except Exception as e:
            logger.warning(f"Could not create index {coll}.{field}: {e}")
    try:
        await ensure_oidc_indexes(db)
    except Exception as e:
        logger.warning(f"Could not create OIDC indexes: {e}")

    # Drop erroneous legacy unique `id_1` indexes (from PHP migration). Our schema derives `id`
    # from Mongo `_id`, so a unique index on a (usually missing/null) `id` field breaks all inserts
    # with "E11000 dup key { id: null }". Safe to drop across app collections.
    for coll in ("chat_messages", "notifications", "suggestions", "watchparties",
                 "payment_transactions", "shows", "settings"):
        try:
            existing = await db[coll].index_information()
            if "id_1" in existing:
                await db[coll].drop_index("id_1")
                logger.warning(f"Dropped erroneous unique index id_1 on {coll}")
        except Exception as e:
            logger.warning(f"Could not check/drop id_1 index on {coll}: {e}")

    # chat_messages indexes for stats/leaderboard/presence performance (best-effort)
    for field in ("user_id", "room", "created_at", "pinned"):
        try:
            await db.chat_messages.create_index(field)
        except Exception as e:
            logger.warning(f"Could not create chat_messages index {field}: {e}")
    try:
        await db.users.create_index("chat_last_seen")
    except Exception as e:
        logger.warning(f"Could not create users.chat_last_seen index: {e}")

    # seed admin (create-only, NON-destructive). Never crash startup if envs are missing.
    try:
        admin_email = (os.environ.get("ADMIN_EMAIL") or "").lower()
        admin_password = os.environ.get("ADMIN_PASSWORD") or ""
        if admin_email and admin_password:
            existing = await db.users.find_one({"email": admin_email})
            if existing is None:
                now_iso = datetime.now(timezone.utc).isoformat()
                await db.users.insert_one({
                    "id": str(uuid.uuid4()),
                    "email": admin_email,
                    "password_hash": hash_password(admin_password),
                    "nickname": "Admin",
                    "avatar_url": "https://api.dicebear.com/9.x/bottts/svg?seed=Admin",
                    "role": "admin",
                    "subscription": "plus",
                    "email_verified": True,
                    "created_at": now_iso,
                    "last_active": now_iso,
                })
            elif "id" not in existing:
                # backfill UUID id for a legacy admin doc
                await db.users.update_one({"_id": existing["_id"]}, {"$set": {"id": str(uuid.uuid4())}})
        else:
            logger.warning("ADMIN_EMAIL/ADMIN_PASSWORD not set — skipping admin seed.")
    except Exception as e:
        logger.warning(f"Admin seed skipped due to error: {e}")

    # Demo seeding runs ONLY in local/dev (guarded by SEED_DEMO) so it never pollutes production.
    seed_demo = os.environ.get("SEED_DEMO", "false").lower() == "true"
    if not seed_demo:
        logger.info("Cartoonix startup complete (SEED_DEMO off)")
        return

    # seed test user (real schema)
    test_email = "test@cartoonix.ro"
    if await db.users.find_one({"email": test_email}) is None:
        now_iso = datetime.now(timezone.utc).isoformat()
        await db.users.insert_one({
            "id": str(uuid.uuid4()),
            "email": test_email,
            "password_hash": hash_password("test1234"),
            "nickname": "Cont Test",
            "avatar_url": "https://api.dicebear.com/9.x/fun-emoji/svg?seed=Ziggy",
            "role": "user",
            "subscription": "free",
            "email_verified": True,
            "created_at": now_iso,
            "last_active": now_iso,
        })
    # seed shows
    if await db.shows.count_documents({}) == 0:
        for i, s in enumerate(DEMO_SHOWS):
            eps = []
            for e in range(1, 7):
                eps.append({
                    "number": e,
                    "title": f"Episodul {e}",
                    "video_url": SAMPLE_VIDEOS[e % len(SAMPLE_VIDEOS)],
                    "duration": "22 min",
                })
            doc = dict(s)
            doc["vps_path"] = f"/var/www/cartoons/{s['title'].lower().replace(' ', '_')}"
            doc["episodes"] = eps
            doc["created_at"] = datetime.now(timezone.utc).isoformat()
            await db.shows.insert_one(doc)
    # seed notifications
    if await db.notifications.count_documents({}) == 0:
        base = datetime.now(timezone.utc)
        seed_notifs = [
            {
                "title": "Cartoonix PLUS – beneficii noi!",
                "body": "Descoperă noile beneficii exclusive pentru abonații PLUS: fără reclame, acces la secțiuni speciale și multe altele!\n\nSuntem încântați să vă prezentăm noile beneficii disponibile pentru abonații Cartoonix PLUS!\nAm lucrat la îmbunătățirea experienței voastre și am adăugat funcționalități noi, gândite special pentru comunitatea noastră.",
                "category": "noutate",
                "cta_label": "Abonează-te acum",
                "cta_link": "/plus",
                "created_at": base.isoformat(),
            },
            {
                "title": "Eveniment de Halloween",
                "body": "Pregătim un eveniment special de Halloween cu premii și surprize! Stai aproape pentru mai multe detalii.",
                "category": "eveniment",
                "cta_label": "",
                "cta_link": "",
                "created_at": (base - timedelta(days=1)).isoformat(),
            },
            {
                "title": "Secțiunea Live TV – în BETA!",
                "body": "Funcția Live TV este acum disponibilă în versiune BETA pentru abonații PLUS. Testează și oferă-ne feedback!",
                "category": "update",
                "cta_label": "Vezi Live TV",
                "cta_link": "/live",
                "created_at": (base - timedelta(days=2)).isoformat(),
            },
            {
                "title": "Îmbunătățiri de securitate",
                "body": "Am implementat noi măsuri de securitate pentru a-ți proteja contul și datele personale.",
                "category": "sistem",
                "cta_label": "",
                "cta_link": "",
                "created_at": (base - timedelta(days=4)).isoformat(),
            },
            {
                "title": "Concurs: cele mai frumoase amintiri",
                "body": "Participă la concursul nostru și poți câștiga premii uimitoare! Află mai multe în secțiunea dedicată.",
                "category": "concurs",
                "cta_label": "Participă",
                "cta_link": "/lobby",
                "created_at": (base - timedelta(days=5)).isoformat(),
            },
        ]
        await db.notifications.insert_many(seed_notifs)
    logger.info("Cartoonix startup complete")


@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()
