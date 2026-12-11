"""English PDF documents for Stripe dispute evidence and NIX audit exports (reportlab)."""
import io
from datetime import datetime, timezone
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

from pathlib import Path
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

_FONT_DIR = Path(__file__).parent / "fonts"
try:  # Unicode font (Romanian diacritics in names / product titles)
    pdfmetrics.registerFont(TTFont("DejaVu", str(_FONT_DIR / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont("DejaVu-Bold", str(_FONT_DIR / "DejaVuSans-Bold.ttf")))
    F, FB = "DejaVu", "DejaVu-Bold"
except Exception:
    F, FB = "Helvetica", "Helvetica-Bold"

BRAND = colors.HexColor("#b3121a")
GREY = colors.HexColor("#555555")
LIGHT = colors.HexColor("#f3f3f3")

_ss = getSampleStyleSheet()
H1 = ParagraphStyle("H1", parent=_ss["Heading1"], fontName=FB, fontSize=17, textColor=BRAND, spaceAfter=2)
H2 = ParagraphStyle("H2", parent=_ss["Heading2"], fontName=FB, fontSize=11.5, textColor=colors.black,
                    spaceBefore=10, spaceAfter=4)
BODY = ParagraphStyle("B", parent=_ss["BodyText"], fontName=F, fontSize=8.8, leading=11.5, alignment=TA_LEFT)
SMALL = ParagraphStyle("S", parent=BODY, fontSize=7.2, leading=9, textColor=GREY)
CELL = ParagraphStyle("C", parent=BODY, fontSize=7.4, leading=9)
CELLB = ParagraphStyle("CB", parent=CELL, fontName=FB)


def _p(text, style=BODY):
    return Paragraph(escape("" if text is None else str(text)).replace("\n", "<br/>"), style)


def fmt_dt(iso) -> str:
    if not iso:
        return "—"
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    except Exception:
        return str(iso)


def fmt_delta(seconds) -> str:
    if seconds is None:
        return "—"
    s = int(abs(seconds))
    d, rem = divmod(s, 86400)
    h, rem = divmod(rem, 3600)
    m, sec = divmod(rem, 60)
    parts = ([f"{d} day(s)"] if d else []) + ([f"{h} h"] if h else []) + ([f"{m} min"] if m else []) + [f"{sec} s"]
    return " ".join(parts)


def _kv_table(rows, col1=55 * mm, col2=None):
    data = [[_p(k, CELLB), _p(v if v not in (None, "") else "—", CELL)] for k, v in rows]
    t = Table(data, colWidths=[col1, col2 or (180 * mm - col1)])
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (0, -1), LIGHT),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cccccc")),
        ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
    ]))
    return t


def _grid(header, rows, widths):
    data = [[_p(h, CELLB) for h in header]] + [[_p(c, CELL) for c in r] for r in rows]
    t = Table(data, colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e6e6e6")),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cccccc")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#fafafa")]),
        ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))
    return t


def _footer(generated_at, title):
    def draw(canvas, doc):
        canvas.saveState()
        canvas.setFont(F, 7)
        canvas.setFillColor(GREY)
        w, _h = doc.pagesize
        canvas.drawString(doc.leftMargin, 8 * mm, f"{title} — generated {generated_at}")
        canvas.drawRightString(w - doc.rightMargin, 8 * mm, f"Page {doc.page}")
        canvas.restoreState()
    return draw


def build_dispute_pdf(d: dict) -> bytes:
    """d keys: merchant, platform_url, txn, account, delivery, timeline, benefits, auth, first_use_seconds,
    generated_at, reconciliation, integrity."""
    buf = io.BytesIO()
    title = "Cartoonix — Stripe Dispute Evidence"
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=14 * mm,
                            bottomMargin=15 * mm, title=title, author=d["merchant"]["name"])
    m, t, a, dl = d["merchant"], d["txn"], d["account"], d["delivery"]
    el = [
        _p("Dispute Evidence — Digital Goods Delivery Report", H1),
        _p(f"Stripe Payment Intent {t.get('payment_intent_id') or '—'}  ·  Generated {d['generated_at']}", SMALL),
        Spacer(1, 6),
        _p(
            "This document provides evidence that the payment referenced below was authorised by the holder of a "
            f"registered Cartoonix account, that the purchased virtual currency (NIX) was delivered automatically "
            "to that account immediately after Stripe confirmed the payment, and that the account holder subsequently "
            "used the delivered NIX and received in-platform benefits. All records come from the merchant's "
            "append-only audit log; timestamps are in UTC."),
        _p("1. Merchant", H2),
        _kv_table([
            ("Legal name", m.get("name")), ("Company ID (CUI)", m.get("cui")),
            ("Trade register no.", m.get("reg_com")),
            ("Registered address", f"{m.get('address')}, {m.get('city')}, {m.get('county')}, Romania"),
            ("Platform", f"Cartoonix — {d.get('platform_url') or ''}"),
            ("Product sold", "Donation with automatic credit of NIX, the platform's virtual currency (digital goods, "
                             "delivered instantly to the customer's account; non-physical, no shipping)."),
        ]),
        _p("2. Stripe transaction", H2),
        _kv_table([
            ("Payment Intent ID", t.get("payment_intent_id")), ("Charge ID", t.get("charge_id")),
            ("Checkout Session ID", t.get("session_id")), ("Customer ID", t.get("customer_id")),
            ("Webhook Event ID", t.get("event_id")),
            ("Amount paid", f"{t.get('amount')} {t.get('currency')}"),
            ("Payment status", t.get("payment_status")),
            ("Card", t.get("card")),
            ("Payment initiated at", fmt_dt(t.get("created_at"))),
            ("Payment confirmed by Stripe at", fmt_dt(t.get("payment_confirmed_at"))),
            ("Server-side verification", t.get("verified_via")),
            ("Stripe mode", "Live" if t.get("livemode") else "Test"),
            ("Invoice number", t.get("invoice_number")),
            ("Stripe Dashboard", t.get("dashboard_url")),
        ]),
    ]
    rec = d.get("reconciliation")
    if rec:
        el += [Spacer(1, 3), _p(
            f"Note: the Stripe identifiers of this historical transaction were recovered on {fmt_dt(rec.get('reconciled_at'))} "
            f"from {rec.get('source')} and verified by: {', '.join(rec.get('checks') or [])}. Original records were not modified.", SMALL)]
    el += [
        _p("3. Beneficiary account (customer)", H2),
        _kv_table([
            ("Internal user ID", a.get("id")), ("Username", a.get("username")), ("E-mail", a.get("email")),
            ("E-mail verified", "Yes" if a.get("email_verified") else "No / unknown"),
            ("Account created", fmt_dt(a.get("created_at"))), ("Last login", fmt_dt(a.get("last_login"))),
            ("Last activity", fmt_dt(a.get("last_active"))),
            ("Previous successful payments", a.get("previous_payments")),
            ("Current NIX balance", a.get("current_balance")),
        ]),
        _p("4. Proof of automatic NIX delivery", H2),
        _kv_table([
            ("NIX credited", dl.get("nix")), ("Balance before credit", dl.get("balance_before")),
            ("Balance after credit", dl.get("balance_after")), ("Credited at", fmt_dt(dl.get("credited_at"))),
            ("Delay payment → credit", fmt_delta(dl.get("delay_seconds"))),
            ("Delivery method", "Automatic, by the server, only after verifying the payment directly with the Stripe API"),
            ("Audit operation ID", dl.get("op_id")),
            ("Audit record integrity", d.get("integrity")),
        ]),
        _p("5. Usage of the delivered NIX after payment", H2),
        _kv_table([
            ("First usage after credit", fmt_dt(d.get("first_use_at"))),
            ("Time between credit and first usage", fmt_delta(d.get("first_use_seconds"))),
            ("Operations after payment", str(len(d.get("timeline") or []))),
        ]),
        Spacer(1, 4),
    ]
    tl = d.get("timeline") or []
    if tl:
        el.append(_grid(
            ["Date (UTC)", "Operation ID", "Action", "Δ", "Balance before → after", "Product / benefit", "IP / session"],
            [[fmt_dt(r.get("created_at")), r.get("op_id"), r.get("action"), r.get("amount"),
              f"{r.get('balance_before', '—')} → {r.get('balance_after', '—')}", r.get("product"),
              f"{r.get('ip') or '—'} ({r.get('ip_source') or 'n/a'})\n{r.get('session_audit_id') or ''}"] for r in tl],
            [24 * mm, 30 * mm, 17 * mm, 15 * mm, 22 * mm, 40 * mm, 32 * mm]))
    else:
        el.append(_p("No usage recorded after the payment.", BODY))
    ben = d.get("benefits") or []
    el.append(_p("6. Benefits and rewards obtained", H2))
    if ben:
        el.append(_grid(["Date (UTC)", "Benefit", "Reference"], [[fmt_dt(b.get("at")), b.get("title"), b.get("ref")] for b in ben],
                        [32 * mm, 108 * mm, 40 * mm]))
    else:
        el.append(_p("No benefits recorded after the payment.", BODY))
    au = d.get("auth") or []
    el.append(_p("7. Authentication data available", H2))
    el.append(_p("Session identifiers are one-way SHA-256 fingerprints of the access token (tokens are never stored). "
                 "IP addresses are taken from Cloudflare's CF-Connecting-IP header when the request is verified to come "
                 "from a Cloudflare edge.", SMALL))
    if au:
        el.append(_grid(["Date (UTC)", "Event", "IP (source, country)", "User agent", "Session ID"],
                        [[fmt_dt(x.get("at")), x.get("event"), f"{x.get('ip') or '—'} ({x.get('ip_source') or 'n/a'}, {x.get('ip_country') or '—'})",
                          (x.get("user_agent") or "—")[:120], x.get("session_audit_id")] for x in au],
                        [24 * mm, 28 * mm, 40 * mm, 56 * mm, 32 * mm]))
    else:
        el.append(_p("No login events recorded for this account in the retention window.", BODY))
    el += [
        _p("8. Unique operation identifiers", H2),
        _p(", ".join([dl.get("op_id") or "—"] + [r.get("op_id") for r in tl if r.get("op_id")])[:6000], SMALL),
        Spacer(1, 8),
        _p(f"Document generated on {d['generated_at']} by {m.get('name')} from the Cartoonix append-only audit log. "
           "No card numbers, CVV codes, passwords, authentication tokens or API keys are stored or shown.", SMALL),
    ]
    doc.build(el, onFirstPage=_footer(d["generated_at"], title), onLaterPages=_footer(d["generated_at"], title))
    return buf.getvalue()


def build_audit_pdf(records: list, filters: dict, generated_at: str) -> bytes:
    buf = io.BytesIO()
    title = "Cartoonix — NIX Audit Log Export"
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm, topMargin=12 * mm,
                            bottomMargin=14 * mm, title=title)
    flt = ", ".join(f"{k}={v}" for k, v in filters.items() if v) or "none"
    el = [_p("NIX Audit Log Export", H1), _p(f"Generated {generated_at} · Filters: {flt} · Records: {len(records)}", SMALL),
          Spacer(1, 6)]
    rows = []
    for r in records:
        st = r.get("stripe") or {}
        req = r.get("request") or {}
        rows.append([
            fmt_dt(r.get("created_at")), f"#{r.get('seq')}\n{r.get('op_id')}",
            f"{r.get('username') or '—'}\n{r.get('email') or ''}\n{r.get('user_id') or ''}",
            f"{r.get('action')} ({r.get('asset')})", r.get("amount"),
            f"{r.get('balance_before', '—')} → {r.get('balance_after', '—')}",
            f"{r.get('product') or '—'} ×{r.get('quantity')}\n{r.get('purchase_id') or ''}",
            "\n".join(x for x in [st.get("payment_intent_id"), st.get("charge_id")] if x) or "—",
            f"{req.get('ip') or '—'} ({req.get('ip_source') or 'n/a'})\n{req.get('session_audit_id') or ''}",
            r.get("status"),
        ])
    el.append(_grid(["Date (UTC)", "Seq / Operation", "User", "Action", "Amount", "Before → after", "Product / purchase",
                     "Stripe PI / Charge", "IP / session", "Status"], rows,
                    [24 * mm, 34 * mm, 38 * mm, 20 * mm, 13 * mm, 20 * mm, 42 * mm, 30 * mm, 33 * mm, 13 * mm]))
    doc.build(el, onFirstPage=_footer(generated_at, title), onLaterPages=_footer(generated_at, title))
    return buf.getvalue()


__all__ = ["build_dispute_pdf", "build_audit_pdf", "fmt_dt", "fmt_delta", "KeepTogether", "PageBreak"]
