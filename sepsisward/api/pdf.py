"""PDF versions of the reports, for printing or attaching to clinical notes.

report_pdf:   the patient decision report (SBAR), several pages: header, summary, S, B (with a risk trend chart),
              A (score tables, organ systems, model reasons), R (grouped actions), timeline, sign-off, sources.
handover_pdf: the shift handover for the whole ward, one row per bed, most urgent first.
"""
from __future__ import annotations

import datetime as dt
import io

from reportlab.graphics.charts.lineplots import LinePlot
from reportlab.graphics.shapes import Drawing, Line, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ST = getSampleStyleSheet()
H1 = ParagraphStyle("h1", parent=ST["Heading1"], fontSize=15, spaceAfter=2)
H2 = ParagraphStyle("h2", parent=ST["Heading2"], fontSize=12, spaceBefore=8, spaceAfter=3, textColor=colors.HexColor("#1f3b73"))
H3 = ParagraphStyle("h3", parent=ST["Heading3"], fontSize=10, spaceBefore=5, spaceAfter=2)
BODY = ParagraphStyle("body", parent=ST["BodyText"], fontSize=9, leading=12)
SMALL = ParagraphStyle("small", parent=BODY, fontSize=8, leading=10, textColor=colors.HexColor("#555555"))
CELL = ParagraphStyle("cell", parent=BODY, fontSize=8, leading=10)
LEVEL_COLOUR = {"critical": "#c62828", "high": "#e65100", "watch": "#b26a00", "stable": "#2e7d32"}
GRID = [("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#bbbbbb")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2f8")), ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8),
        ("FONT", (0, 1), (-1, -1), "Helvetica", 8), ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]



GLYPHS = {"↑": "+", "↓": "−", "→": "->", "⁹": "<super>9</super>"}


def P(text, style):
    """A Paragraph with the few characters the built-in PDF fonts cannot draw replaced."""
    text = str(text)
    for a, b in GLYPHS.items():
        text = text.replace(a, b)
    return Paragraph(text, style)

def _t(rows, widths, extra=()):
    t = Table([[c if isinstance(c, Paragraph) else P(str(c), CELL) for c in r] for r in rows],
              colWidths=[w * mm for w in widths], repeatRows=1)
    t.setStyle(TableStyle(GRID + list(extra)))
    return t


def _pct(x):
    return "–" if x is None else f"{x:.1%}"


def _chg(x):
    return "–" if x is None else f"{x:+.1f}"


def _when(ts):
    return dt.datetime.fromtimestamp(ts).strftime("%d %b %Y, %H:%M:%S")


def _risk_chart(series, line):
    d = Drawing(170 * mm, 45 * mm)
    if len(series) < 2:
        d.add(String(0, 60, "Risk trend appears after a few hours.", fontSize=8))
        return d
    lp = LinePlot()
    lp.x, lp.y, lp.width, lp.height = 30, 20, 150 * mm, 32 * mm
    pts = [(p["hour"], p["risk"] * 100) for p in series]
    lp.data = [pts]
    lp.lines[0].strokeColor = colors.HexColor("#1f5fbf")
    lp.lines[0].strokeWidth = 1.5
    top = max(max(p[1] for p in pts), (line or 0) * 100) * 1.2
    lp.yValueAxis.valueMin, lp.yValueAxis.valueMax = 0, top
    lp.xValueAxis.valueMin, lp.xValueAxis.valueMax = pts[0][0], max(pts[-1][0], pts[0][0] + 1)
    lp.yValueAxis.labels.fontSize = lp.xValueAxis.labels.fontSize = 7
    lp.yValueAxis.labelTextFormat = "%.1f%%"
    d.add(lp)
    if line:
        y = lp.y + lp.height * (line * 100 / top)
        d.add(Line(lp.x, y, lp.x + lp.width, y, strokeColor=colors.HexColor("#c62828"), strokeDashArray=[3, 3]))
        d.add(String(lp.x + lp.width - 60, y + 3, f"alert line {line:.1%}", fontSize=7, fillColor=colors.HexColor("#c62828")))
    d.add(String(lp.x + lp.width / 2 - 20, 2, "ICU hour", fontSize=7))
    return d


def report_pdf(r: dict) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=12 * mm,
                            title=f"Decision report {r['header']['report_id']}")
    h, s, b, a, summ = r["header"], r["situation"], r["background"], r["assessment"], r["summary"]
    age = f"{h['age']:.0f}" if h.get("age") else "?"
    out = [P("Sepsis decision support report (SBAR)", H1),
           _t([["Report", "Bed", "Patient", "Age / sex", "ICU hour", "Generated", "Triggered by", "Author"],
               [h["report_id"], h["bed"], h["patient"], f"{age} / {h['sex']}", h["icu_hour"], _when(h["generated_at"]),
                h["trigger"], h["author"]]], [14, 14, 22, 20, 14, 33, 30, 35]), Spacer(1, 6)]

    colour = colors.HexColor(LEVEL_COLOUR.get(summ["level"], "#333333"))
    box = [[P(f"<b>Status: {summ['level'].upper()}</b> — {summ['headline']}", BODY)]] + \
          [[P("• " + p, BODY)] for p in summ["points"]]
    t = Table(box, colWidths=[182 * mm])
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 1.2, colour), ("LEFTPADDING", (0, 0), (-1, -1), 6),
                           ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f7f7f7"))]))
    out += [t]

    out += [P("S — Situation", H2)] + ([P(s["text"], BODY), Spacer(1, 3)] if s.get("text") else []) + [_t([
        ["Sepsis risk (next 6 h)", "Alert line", "Times the line", "NEWS2", "NEWS2 band", "Red-zone vitals"],
        [_pct(s["risk"]), _pct(s["alert_line"]), f"{s['times_line']:.1f}×" if s["times_line"] else "–", s["news2"],
         s["band"]["band"], ", ".join(s["red_flags"]) or "none"]], [32, 22, 24, 16, 46, 42])]

    trend = f"rising (CUSUM {b['cusum']:.1f})" if b["rising"] else "not rising"
    out += [P("B — Background", H2),
            P(b.get("text") or f"Trend against own past: {trend}.", BODY),
            P("Sepsis risk over this stay", H3), _risk_chart(b["risk_series"], s["alert_line"]),
            P("Vital-sign trends", H3),
            _t([["Vital sign", "Now", "Change over 6 h", "Change over 24 h"]] +
               [[f"{v['name']} ({v['unit']})", v["now"], _chg(v["change_6h"]), _chg(v["change_24h"])] for v in b["vital_trends"]],
               [60, 30, 40, 40])]

    out += [P("A — Assessment", H2)]
    if a.get("impression"):
        imp = Table([[P(f"<b>Clinical impression: {summ.get('impression', {}).get('label', '')}</b><br/>{a['impression']}", BODY)]],
                    colWidths=[182 * mm])
        imp.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.8, colors.HexColor("#0b5cad")),
                                 ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#eef4fb")), ("LEFTPADDING", (0, 0), (-1, -1), 6)]))
        out += [imp, Spacer(1, 4)]
    if a.get("sirs"):
        sr = a["sirs"]
        out += [P(f"SIRS criteria: {sr['count']} of 4", H3),
                _t([["Criterion", "Value", "Met"]] + [[c["criterion"], c["value"], "–" if c["met"] is None else ("yes" if c["met"] else "no")]
                                                      for c in sr["rows"]], [80, 50, 20]), P(sr["note"], SMALL),
                P("Organ dysfunction screen", H3),
                P("; ".join(a["organ_dysfunction"]) if a["organ_dysfunction"] else "No evidence on available results.", BODY)]
    out += [P("NEWS2 (RCP 2017)", H3),
            _t([["Parameter", "Value", "Points", "Scoring bands"]] +
               [[n["parameter"], n["value"], "–" if n["points"] is None else n["points"], n["bands"]] for n in a["news2"]] +
               [["Total", "", s["news2"], s["band"]["band"]]], [45, 28, 14, 95],
               [("FONT", (0, -1), (-1, -1), "Helvetica-Bold", 8)])]
    q = a["qsofa"]
    out += [P(f"qSOFA: {q['total']} of 3 (mental state is not recorded in this data; 2 or more is a warning)", H3),
            _t([["Criterion", "Value", "Met"]] + [[c["criterion"], c["value"], "–" if c["met"] is None else ("yes" if c["met"] else "no")]
                                                  for c in q["rows"]], [80, 50, 20])]
    out += [P(f"SOFA by organ (partial): total {a['sofa']['total']}", H3),
            _t([["Organ", "Measure", "Value", "Points"]] + [[x["organ"], x["measure"], x["value"], "–" if x["points"] is None else x["points"]]
                                                            for x in a["sofa"]["rows"]], [35, 50, 60, 20]),
            P(a["sofa"]["note"], SMALL)]
    out += [P("Measurements by organ system", H3)]
    for sy in a["systems"]:
        rows = [["Measurement", "Value", "Normal", "Status", "6 h change", "Measured"]] + \
               [[m["name"], f"{m['value']} {m['unit']}".strip(), m["normal"], m["status"], _chg(m["change_6h"]), m["measured"] or "–"]
                for m in sy["rows"]]
        extra = [("TEXTCOLOR", (3, i), (3, i), colors.HexColor("#c62828")) for i, m in enumerate(sy["rows"], 1)
                 if m["status"] in ("low", "high")]
        out.append(KeepTogether([P(f"<b>{sy['system']}</b> — {sy['verdict']}", BODY),
                                 _t(rows, [45, 30, 28, 30, 22, 27], extra), Spacer(1, 3)]))
    if a["why"]:
        out += [P("Why the model gives this risk (SHAP, largest effects first)", H3),
                _t([["Effect", "Explanation"]] + [["raises risk" if f["push"] > 0 else "lowers risk", f["text"]] for f in a["why"]],
                   [25, 157])]
    if a["what_if"]:
        out += [P("What would bring the risk under the alert line (model what-if)", H3)] + \
               [P("• " + w, BODY) for w in a["what_if"]]
    if a["gaps"]:
        out += [P("Missing or out-of-date tests", H3)] + [P("• " + g["text"], BODY) for g in a["gaps"]]

    out += [P("R — Recommendation", H2)]
    for group, items in r["recommendations"].items():
        if items:
            out += [P(group, H3), _t([["", "Action", "Why (this patient)", "Source"]] +
                                             [["[ ]", i["action"], i["why"], i["source"]] for i in items], [8, 70, 58, 46])]

    if r.get("timeline"):
        out += [P("Timeline (most recent first)", H2),
                _t([["ICU hour", "Event", "Detail"]] + [[e["icu_hour"], e["kind"], e["text"]] for e in r["timeline"]], [18, 35, 129])]

    dec = r.get("decision")
    sign = (f"<b>{'Accepted' if dec['agree'] else 'Overridden'}</b> by {dec.get('clinician', 'clinician')}. {dec.get('note', '')}"
            if dec else "Not yet reviewed. Name: ______________  Decision: accept / override  "
                        "Reason: ________________________  Signature: __________")
    out += [P("Clinician sign-off", H2), P(sign, BODY), Spacer(1, 8), P(r["disclaimer"], SMALL),
            P("Sources: " + "; ".join(r["sources"]) + ".", SMALL)]

    def footer(canvas, doc_):
        canvas.setFont("Helvetica", 7)
        canvas.drawString(14 * mm, 7 * mm, f"Sepsis Ward Agents · report {h['report_id']} · {h['bed']} · page {doc_.page}")

    doc.build(out, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


def handover_pdf(r: dict) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm, topMargin=10 * mm, bottomMargin=10 * mm)
    c = r["counts"]
    out = [P(f"Shift handover {r['handover_id']} — ward hour {r['icu_hour']}", H1),
           P(f"Generated {_when(r['generated_at'])} by the {r['author']}. {c['critical']} critical, {c['high']} high, "
                     f"{c['watch']} to watch, {c['stable']} stable. Beds are ranked by need (highest first).", BODY), Spacer(1, 6)]
    rows = [["#", "Bed", "Patient", "Status", "Summary", "Recent events", "Pending"]]
    extra = []
    for i, b in enumerate(r["beds"], 1):
        who = (b["patient"] or "–") + (f"<br/>{b['age']:.0f} y, {b['sex']}, {b['hours_in_icu']} h" if b.get("age") else "")
        rows.append([i, b["bed"], who, (b.get("status") or "").upper(), b["summary"],
                     "<br/>".join(b.get("last_events", [])) or "–", ", ".join(b.get("pending", [])) or "–"])
        if b.get("status") in LEVEL_COLOUR:
            extra.append(("TEXTCOLOR", (3, i), (3, i), colors.HexColor(LEVEL_COLOUR[b["status"]])))
    out.append(_t(rows, [8, 16, 36, 20, 70, 80, 43], extra))
    out += [Spacer(1, 6), P("Decision support only: a clinician decides.", SMALL)]
    doc.build(out)
    return buf.getvalue()
