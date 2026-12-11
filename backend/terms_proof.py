"""'Proof of Terms and Conditions Acceptance' (English PDF).

Only real, verifiable facts are used:
- the user's own database record (created_at, accepted_terms_at, created_by_admin, email_verified);
- the project's Git history (commit hashes and commit times below were read from the repository with
  `git log` / `git show`). The production container has no .git folder, so these facts are recorded here.
  NOTE: a commit time proves when the code was written into the repository, not the exact production deploy time.
"""
import io
from datetime import datetime, timezone
from pathlib import Path

from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer

from evidence_pdf import (BODY, BRAND, F, FB, GREY, H1, H2, SMALL, _kv_table, _p, escape, fmt_dt, A4, colors,
                          ParagraphStyle)

NA = "Not available – not recorded"

# --- Facts from `git log` of this repository ---
BACKEND_TERMS_FIELD = {"commit": "45affe9", "at": "2026-07-29T10:10:24+00:00",
                       "what": "Registration (backend/server.py, register_verify) starts saving accepted_terms_at = server time at account creation."}
FRONTEND_CHECKBOX = {"commit": "21716c0", "at": "2026-08-16T10:32:54+00:00",
                     "what": "Registration form (frontend/src/pages/Register.jsx) gets a mandatory T&C / Community Rules checkbox."}
ADMIN_CREATE = {"commit": "3bd1dd5", "at": "2026-08-21T09:38:52+00:00",
                "what": "Admin 'Create user' added; such accounts also get accepted_terms_at set automatically (no user checkbox)."}
TERMS_VERSIONS = [  # commits that changed frontend/src/pages/Terms.jsx (the public /termeni page)
    {"commit": "8e3df98", "at": "2026-08-16T10:21:22+00:00"},
    {"commit": "9eab279", "at": "2026-08-16T10:28:13+00:00"},
    {"commit": "56d2827", "at": "2026-10-09T14:44:52+00:00"},
]
FRONTEND_CODE = '''const handleStart = async (e) => {
  e.preventDefault();
  if (!agreed) {
    setError("Trebuie să accepți Termenii și Condițiile și Regulamentul Comunității pentru a continua.");
    return;                       // the request is never sent
  }
  ...
<input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} />
<button type="submit" disabled={busy || !agreed}>Continuă</button>'''
SCREENSHOT = Path(__file__).parent / "assets" / "register_form.jpeg"

CODE = ParagraphStyle("Code", parent=BODY, fontName=F, fontSize=7, leading=8.6, backColor=colors.HexColor("#f4f4f4"),
                      borderPadding=4, textColor=colors.HexColor("#222222"))


def _parse(iso):
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def analyse(user: dict) -> dict:
    created = user.get("created_at")
    created = created.isoformat() if isinstance(created, datetime) else created
    acc = user.get("accepted_terms_at")
    acc = acc.isoformat() if isinstance(acc, datetime) else acc
    c = _parse(created)
    by_admin = bool(user.get("created_by_admin"))
    checkbox_in_code = bool(c and c >= _parse(FRONTEND_CHECKBOX["at"]))
    version = None
    if c:
        prior = [v for v in TERMS_VERSIONS if _parse(v["at"]) <= c]
        version = prior[-1] if prior else None
    if by_admin:
        method = "Account created by an administrator (Admin panel). accepted_terms_at was set automatically by the server; the user did not tick a checkbox."
    elif not c:
        method = "Account creation date not recorded."
    elif checkbox_in_code:
        method = ("Self-registration through the public form. At the account creation date the repository code required the T&C checkbox "
                  "before the registration request could be sent, and the e-mail address had to be confirmed with a one-time code.")
    else:
        method = ("Self-registration before the mandatory T&C checkbox existed in the repository code (added "
                  f"{fmt_dt(FRONTEND_CHECKBOX['at'])}). Mandatory acceptance at that time cannot be demonstrated from the code history.")
    return {"created_at": created, "accepted_terms_at": acc, "by_admin": by_admin, "checkbox_in_code": checkbox_in_code,
            "version": version, "method": method, "same_moment": bool(acc and created and acc == created)}


def build_terms_proof_pdf(user: dict, a: dict, platform: dict, generated_at: str) -> bytes:
    buf = io.BytesIO()
    ident = user.get("id")

    def page(canvas, doc):
        canvas.saveState()
        w, h = doc.pagesize
        canvas.setFillColor(BRAND)
        canvas.rect(0, h - 11 * mm, w, 11 * mm, stroke=0, fill=1)
        canvas.setFillColor(colors.white)
        canvas.setFont(FB, 9)
        canvas.drawString(doc.leftMargin, h - 7.3 * mm, (platform.get("platform_name") or "Cartoonix").upper() + "  ·  Terms Acceptance Proof")
        canvas.setFont(F, 7.5)
        canvas.drawRightString(w - doc.rightMargin, h - 7.3 * mm, f"User ID: {ident}")
        canvas.setFillColor(GREY)
        canvas.setFont(F, 7)
        canvas.drawString(doc.leftMargin, 8 * mm, f"Generated {generated_at} · {(platform.get('platform_name') or 'Cartoonix')}"[:110])
        canvas.drawRightString(w - doc.rightMargin, 8 * mm, f"Page {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=17 * mm, bottomMargin=15 * mm,
                            title="Proof of Terms and Conditions Acceptance")
    v = a["version"]
    el = [
        _p("Proof of Terms and Conditions Acceptance", H1),
        _p(f"Report generated {generated_at} from the platform database and the source-code history.", SMALL), Spacer(1, 4),
        _p("1. Account", H2),
        _kv_table([
            ("User ID", ident), ("Username", user.get("nickname") or user.get("name") or NA), ("E-mail", user.get("email") or NA),
            ("E-mail verified", "Yes (one-time code sent to the address)" if user.get("email_verified") else "No / not recorded"),
            ("Account created", fmt_dt(a["created_at"]) if a["created_at"] else NA),
            ("Creation method", a["method"]),
        ]),
        _p("2. Terms acceptance record", H2),
        _kv_table([
            ("T&C acceptance timestamp", (fmt_dt(a["accepted_terms_at"]) + "  (field accepted_terms_at, set by the server)") if a["accepted_terms_at"] else NA),
            ("How the timestamp was recorded", "Written by the server in the same operation that created the account"
             + (" (identical to the creation time)" if a["same_moment"] else "") if a["accepted_terms_at"] else "—"),
            ("T&C version accepted", "Not recorded per user (no version field is stored)."),
            ("T&C page in effect at creation (code history)", f"Terms page as of commit {v['commit']} ({fmt_dt(v['at'])})" if v else ("No Terms page existed in the code at that date" if a["created_at"] else "Not determinable")),
            ("Mandatory checkbox in code at creation date", "Yes" if a["checkbox_in_code"] and not a["by_admin"] else "No / not applicable"),
        ]),
        _p("3. Registration form", H2),
        _p("Current registration form (captured " + generated_at[:10] + "): the 'Continuă' button stays disabled until the checkbox "
           "\"Am citit și am înțeles Termenii și Condițiile și sunt de acord cu Regulamentul Comunității platformei\" is ticked. "
           "The checkbox markup is unchanged in every repository version since commit " + FRONTEND_CHECKBOX["commit"] + ".", SMALL),
    ]
    if SCREENSHOT.exists():
        el.append(Image(str(SCREENSHOT), width=78 * mm, height=78 * mm * 900 / 1100))
    el += [
        _p("4. Technical proof and validation mechanism", H2),
        _p(f"<b>Front-end (browser).</b> Since commit {FRONTEND_CHECKBOX['commit']} ({fmt_dt(FRONTEND_CHECKBOX['at'])}) the form keeps a state "
           "'agreed' bound to the checkbox. The submit button is disabled while it is false, and the submit handler stops before any "
           "network request with an error message if it is false. Relevant code:".replace("<b>", "").replace("</b>", ""), BODY),
        Paragraph(escape(FRONTEND_CODE).replace("\n", "<br/>").replace("  ", "&nbsp;&nbsp;"), CODE), Spacer(1, 4),
        _p(f"Back-end (server). Since commit {BACKEND_TERMS_FIELD['commit']} ({fmt_dt(BACKEND_TERMS_FIELD['at'])}) the server writes "
           "accepted_terms_at when it creates the account, after the e-mail one-time code is verified. The registration API does not "
           "receive or validate a separate acceptance flag; acceptance is enforced by the registration form, and the server "
           "records the moment the account was created through it. Accounts created by an administrator "
           f"(since commit {ADMIN_CREATE['commit']}) also receive this timestamp automatically.", BODY),
        _p("5. Limitations (stated for accuracy)", H2),
        _p("• Commit times prove when the code entered the repository; the exact production deployment time is not recorded in it.\n"
           "• No T&C version identifier, IP address of the registration or browser data of the acceptance is stored for this account.\n"
           "• The screenshot shows the current form; the checkbox block is identical in all versions since its introduction.\n"
           "• This document does not assert who physically operated the account.", SMALL),
    ]
    doc.build(el, onFirstPage=page, onLaterPages=page)
    return buf.getvalue()
