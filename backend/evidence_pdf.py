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


GREEN = colors.HexColor("#15803d")
GREEN_BG = colors.HexColor("#e8f6ec")
RED = colors.HexColor("#b91c1c")
RED_BG = colors.HexColor("#fdecec")
NA = "Not available – historical record"


def _v(x, na=NA):
    return na if x is None or x == "" else x


def _yn(x):
    return NA if x is None else ("Yes" if x else "No")


def _cards(items):
    """Executive-summary KPI tiles: list of (label, value, tone)."""
    cells, row = [], []
    for label, value, tone in items:
        col = GREEN if tone == "g" else RED if tone == "r" else colors.black
        row.append([Paragraph(f'<font size="6.8" color="#666666">{escape(label.upper())}</font>', CELL),
                    Paragraph(f'<font size="{10.5 if len(str(value)) < 16 else 8.5}" color="{col.hexval().replace("0x", "#")}"><b>{escape(str(value))}</b></font>', CELL)])
        if len(row) == 4:
            cells.append(row)
            row = []
    if row:
        cells.append(row + [["", ""]] * (4 - len(row)))
    data = [[Table([[c[0]], [c[1]]], colWidths=[43 * mm]) if c != ["", ""] else "" for c in r] for r in cells]
    t = Table(data, colWidths=[45 * mm] * 4)
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.4, colors.HexColor("#d4d4d4")),
                           ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d4d4d4")),
                           ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fafafa")),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 3)]))
    return t


def _event_rows(events, limit):
    rows, styles = [], []
    for i, ev in enumerate(events[:limit], start=1):
        amt = ev.get("amount")
        neg = (isinstance(amt, (int, float)) and amt < 0) or ev.get("action") == "key_use"
        sign = (f"+{amt}" if isinstance(amt, (int, float)) and amt >= 0 else str(amt)) if amt is not None else "—"
        bal = f"{ev['before']} → {ev['after']}" if ev.get("before") is not None and ev.get("after") is not None else NA
        rows.append([fmt_dt(ev.get("at")), f"+{fmt_delta(ev.get('since_credit_s'))}" if ev.get("since_credit_s") is not None else "—",
                     f"{ev.get('action')} {ev.get('asset') or ''}".strip(), f"{sign} {ev.get('asset') or ''}".strip(), bal,
                     ev.get("product") or "—",
                     f"{ev.get('op_id')}\n{'append-only audit log' if ev.get('origin') == 'audit' else 'legacy ledger (pre-audit system)'}"])
        styles.append(("TEXTCOLOR", (3, i), (3, i), RED if neg else GREEN))
        styles.append(("BACKGROUND", (0, i), (-1, i), RED_BG if neg else GREEN_BG))
    t = _grid(["Date (UTC)", "After credit", "Type", "Amount", "Balance", "Product / benefit", "Operation ID / origin"], rows,
              [24 * mm, 20 * mm, 18 * mm, 18 * mm, 20 * mm, 42 * mm, 38 * mm])
    t.setStyle(TableStyle(styles))
    return t


def build_dispute_pdf(d: dict) -> bytes:
    buf = io.BytesIO()
    t, dl, us, a, ent = d["txn"], d["delivery"], d["usage"], d["account"], d["entities"]
    ident = t.get("payment_intent_id") or t.get("session_id")
    title = f"{ent.get('platform_name') or 'Cartoonix'} · Dispute Evidence – Digital Goods Delivery Report"

    def page(canvas, doc):
        canvas.saveState()
        w, h = doc.pagesize
        canvas.setFillColor(BRAND)
        canvas.rect(0, h - 11 * mm, w, 11 * mm, stroke=0, fill=1)
        canvas.setFillColor(colors.white)
        canvas.setFont(FB, 9)
        canvas.drawString(doc.leftMargin, h - 7.3 * mm, (ent.get("platform_name") or "Cartoonix").upper() + "  ·  Dispute Evidence")
        canvas.setFont(F, 7.5)
        canvas.drawRightString(w - doc.rightMargin, h - 7.3 * mm, f"Stripe transaction: {ident}")
        canvas.setFillColor(GREY)
        canvas.setFont(F, 7)
        canvas.drawString(doc.leftMargin, 8 * mm, f"Generated {d['generated_at']} · {ent.get('platform_name')} {ent.get('platform_url') or ''}")
        canvas.drawRightString(w - doc.rightMargin, 8 * mm, f"Page {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=17 * mm, bottomMargin=15 * mm,
                            title=title, author=ent.get("platform_operator") or "")
    use_txt = (f"+{fmt_delta(us['first_use_s'])}" if us.get("first_use_s") is not None else "No usage recorded")
    bal = f"{dl['before']} → {dl['after']}" if dl.get("before") is not None and dl.get("after") is not None else "Not available"
    el = [
        _p("Dispute Evidence – Digital Goods Delivery Report", H1),
        _p(f"Checkout Session {t.get('session_id')} · Report generated {d['generated_at']}", SMALL), Spacer(1, 5),
        _p("1. Executive Summary – Proof of Delivery and Usage", H2),
        _cards([("Amount paid", f"{t['amount']:.2f} {t['currency']}", ""), ("NIX credited", f"+{dl['nix']}", "g"),
                ("Credited at", fmt_dt(dl.get("credited_at"))[:16] + " UTC" if dl.get("credited_at") else "Not available", ""), ("Time to first usage", use_txt, ""),
                ("NIX spent after credit", f"-{us['nix_spent_window']}" if us["nix_spent_window"] else "0", "r" if us["nix_spent_window"] else ""),
                ("NIX spent ≤60 s after credit", f"-{us['nix_spent_60s']}" if us.get("nix_spent_60s") else "0", "r" if us.get("nix_spent_60s") else ""),
                ("Shop transactions / items", f"{us.get('shop_txns', 0)} / {us.get('items_qty', 0)}", ""),
                ("Rewards obtained", f"{len(us['rewards'])}" + (f" · +{us['rewards_nix']} NIX" if us.get("rewards_nix") else ""), "g" if us.get("rewards_nix") else ""),
                ("Balance before → after", bal, "")]),
        Spacer(1, 5), _p(d.get("summary") or "", BODY),
    ]
    if us["products"]:
        el.append(_p("Products purchased with NIX after the credit: " + "; ".join(f"{k} ×{v}" for k, v in us["products"].items()), SMALL))
    if d["disputes"]:
        x = d["disputes"][0]
        el.append(_p(f"Dispute on record: {x.get('id') or NA} · reason: {x.get('reason') or NA} · network reason code: {x.get('network_reason_code') or 'Not available'} · status: {x.get('status') or NA}", SMALL))
    el += [
        _p("2. Entities", H2),
        _kv_table([("Stripe registered merchant", ent.get("stripe_merchant")), ("Platform operator", ent.get("platform_operator")),
                   ("Invoice issuer", ent.get("invoice_issuer")), ("Platform name", ent.get("platform_name")),
                   ("Platform URL", _v(ent.get("platform_url"), "Not configured")),
                   ("Product", "Virtual currency (NIX), a digital good delivered instantly to the customer's online account; no shipping.")]),
        _p("3. Stripe payment details", H2),
        _kv_table([("Payment Intent ID", _v(t.get("payment_intent_id"))), ("Charge ID", _v(t.get("charge_id"))),
                   ("Checkout Session ID", t.get("session_id")), ("Customer ID", _v(t.get("customer_id"), "Not available (guest checkout)")),
                   ("Webhook Event ID", _v(t.get("event_id"))), ("Identifiers source", d.get("ids_origin")),
                   ("Payment status", f"{t.get('payment_status')} (Stripe: {t.get('stripe_status') or 'not available'})"),
                   ("Payment initiated / confirmed", f"{fmt_dt(t.get('initiated_at')) if t.get('initiated_at') else NA} / {fmt_dt(t.get('confirmed_at')) if t.get('confirmed_at') else NA}"
                    + (f"  (confirmation time source: {t['confirmed_source']})" if t.get("confirmed_source") else "")),
                   ("Card", f"{(t.get('card_brand') or '').upper()} •••• {t.get('card_last4')} ({t.get('card_country') or '—'})" if t.get("card_last4") else "Not available"),
                   ("3D Secure", _v(t.get("three_d_secure"), "Not available / not performed")),
                   ("Billing name / e-mail", f"{_v(t.get('billing_name'), 'Not provided')} / {_v(t.get('billing_email'), 'Not provided')}"),
                   ("Checkout e-mail", _v(t.get("checkout_email"), "Not available")),
                   ("Payer IP address", "Not available via the Stripe API for Checkout payments"),
                   ("Stripe metadata.user_id", (f"{t['metadata_user_id']} – {'MATCHES' if t.get('metadata_match') else 'DOES NOT MATCH'} the internal account ID")
                    if t.get("metadata_user_id") else "Not available"),
                   ("Refunds", (f"Refunded {t.get('amount_refunded')}" if t.get("refunded") or t.get("amount_refunded") else "None") if t.get("refunded") is not None else "Not available"),
                   ("Receipt URL", _v(t.get("receipt_url"), "Not available")), ("Invoice number", _v(t.get("invoice_number"), "Not available")),
                   ("Stripe mode", "Live" if t.get("livemode") else "Test")] + ([("Stripe live lookup", "Could not retrieve additional details: " + t["stripe_lookup_error"])] if t.get("stripe_lookup_error") else [])),
    ]
    if d.get("reconciliation"):
        r = d["reconciliation"]
        el.append(_p(f"Reconciliation note: identifiers recovered on {fmt_dt(r.get('reconciled_at'))} from {r.get('source')}; checks passed: "
                     f"{', '.join(r.get('checks') or [])}. Original records were not modified.", SMALL))
    el += [
        _p("4. Proof of digital delivery", H2),
        _kv_table([("Beneficiary account", f"{a.get('username') or '—'} · {a.get('email') or '—'} · internal ID {a.get('id')}"),
                   ("Account created / last login", f"{fmt_dt(a.get('created_at')) if a.get('created_at') else NA} / {fmt_dt(a.get('last_login')) if a.get('last_login') else NA}"),
                   ("E-mail verified", _yn(a.get("email_verified"))),
                   ("NIX credited", f"+{dl['nix']}" + (f" (base {dl['base']} + {dl['bonus_percent']}% bonus)" if dl.get("bonus_percent") else "")),
                   ("Credited at (exact)", (dl.get("credited_at") or NA) + (f"  · source: {dl.get('credited_at_source')}" if dl.get("credited_at_source") else "")),
                   ("Delay payment → credit", fmt_delta(dl["delay_s"]) if dl.get("delay_s") is not None else NA),
                   ("Balance before → after", bal if dl.get("before") is not None else NA),
                   ("Delivery method", "Automatic server-side credit after the payment was verified with the Stripe API" if dl["op_origin"] == "audit"
                    else "Automatic server-side credit (legacy system, before the append-only audit log)"),
                   ("Original operation ID", dl.get("op_id")),
                   ("Record origin / integrity", dl.get("integrity") or "Legacy record – not part of the append-only audit log"),
                   ("Other paid transactions of this account", f"{a.get('previous_payments')} (same amount: {a.get('same_amount_payments')})")]),
        _p("5. Digital product usage timeline (credit → next top-up)", H2),
    ]
    w = us["window"]
    if w:
        el.append(_p("Green = NIX/keys credited, red = NIX spent or keys used. Usage is shown as recorded on the shared balance and is not attributed to a specific payment."
                     + (f" Window ends at the next top-up on {fmt_dt(us['next_topup_at'])}." if us.get("next_topup_at") else ""), SMALL))
        el.append(_event_rows(w, 25))
        if len(w) > 25:
            el.append(_p(f"{len(w) - 25} further operations in this window are listed in Appendix A.", SMALL))
    else:
        el.append(_p("No account activity was recorded after the credit.", BODY))
    if us["rewards"]:
        el.append(Spacer(1, 3))
        el.append(_grid(["Date (UTC)", "Reward obtained", "NIX", "Reference / origin"],
                        [[fmt_dt(r.get("at")), r.get("title"), f"+{r['nix']}" if r.get("nix") else "—",
                          f"{r.get('ref')}\n{'append-only audit log' if r.get('origin') == 'audit' else 'legacy ledger' if r.get('origin') == 'legacy' else 'reward record'}"]
                         for r in us["rewards"][:15]], [28 * mm, 92 * mm, 16 * mm, 44 * mm]))
    if d.get("auth"):
        el.append(_p("6. Account access records", H2))
        el.append(_p("Session IDs are one-way SHA-256 fingerprints of the access token (tokens are never stored). IPs come from Cloudflare when verified.", SMALL))
        el.append(_grid(["Date (UTC)", "Event", "IP (source, country)", "User agent", "Session ID"],
                        [[fmt_dt(x.get("at")), x.get("event"), f"{x.get('ip') or '—'} ({x.get('ip_source') or 'n/a'}, {x.get('ip_country') or '—'})",
                          (x.get("user_agent") or "—")[:90], x.get("session_audit_id")] for x in d["auth"][:8]],
                        [24 * mm, 24 * mm, 42 * mm, 58 * mm, 32 * mm]))
    if len(us["all"]) > len(w[:25]):
        el += [PageBreak(), _p("Appendix A – Extended account history after the credit", H2),
               _p("All recorded NIX/key operations after the credit, including later top-ups (shown for completeness).", SMALL),
               _event_rows(us["all"], 300)]
    el += [Spacer(1, 6), _p("No card numbers, CVV codes, passwords, authentication tokens or API keys are stored or shown. "
                            "Information that the systems did not record is marked as not available instead of being estimated.", SMALL)]
    doc.build(el, onFirstPage=page, onLaterPages=page)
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
